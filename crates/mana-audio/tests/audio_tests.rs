use mana_audio::{
    compute_rms, compute_zcr, decode_base64, encode_base64, encode_pcm16_base64,
    le_bytes_to_pcm16, list_input_devices, noise_frame, pcm16_to_le_bytes, silence_frame,
    sine_wave_frame, speech_like_frame, AudioPipeline, CaptureBackend, EnergyVad, EnergyVadConfig,
    FallbackWakeEngine, MockAudioSource, MockWakeEngine, PcmRingBuffer, PipelineConfig,
    PipelineEvent, PipelineState, SubprocessAudioSource, VadEngine, WakeWordEngine, CHANNELS,
    FRAME_SAMPLES, SAMPLE_RATE,
};

#[test]
fn canonical_audio_constants_match_spec() {
    assert_eq!(SAMPLE_RATE, 16_000);
    assert_eq!(FRAME_SAMPLES, 1280);
    assert_eq!(CHANNELS, 1);
}

#[test]
fn ring_buffer_handles_wrap_around_and_pre_roll_extraction() {
    let mut rb = PcmRingBuffer::new(5);
    assert!(rb.is_empty());
    assert!(!rb.is_full());
    assert_eq!(rb.capacity(), 5);

    rb.push_slice(&[1, 2, 3]);
    assert_eq!(rb.len(), 3);
    assert_eq!(rb.snapshot(), vec![1, 2, 3]);

    // Wrap around with 4 more samples -> retains [3, 4, 5, 6, 7]
    rb.push_slice(&[4, 5, 6, 7]);
    assert!(rb.is_full());
    assert_eq!(rb.len(), 5);
    assert_eq!(rb.snapshot(), vec![3, 4, 5, 6, 7]);
    assert_eq!(rb.last_n(3), vec![5, 6, 7]);

    // Push individual samples across wrap boundary
    rb.push(8);
    rb.push(9);
    assert_eq!(rb.snapshot(), vec![5, 6, 7, 8, 9]);

    // Push slice larger than capacity -> keeps trailing 5 samples
    rb.push_slice(&[10, 11, 12, 13, 14, 15, 16]);
    assert_eq!(rb.snapshot(), vec![12, 13, 14, 15, 16]);

    let drained = rb.drain_ordered();
    assert_eq!(drained, vec![12, 13, 14, 15, 16]);
    assert!(rb.is_empty());
    assert_eq!(rb.len(), 0);
}

#[test]
fn ring_buffer_from_duration_and_zero_capacity_are_safe() {
    let rb = PcmRingBuffer::from_duration_ms(640, SAMPLE_RATE);
    assert_eq!(rb.capacity(), 10_240);

    let mut zero = PcmRingBuffer::new(0);
    zero.push(42);
    zero.push_slice(&[1, 2, 3]);
    assert!(zero.is_empty());
    assert!(!zero.is_full());
    assert_eq!(zero.drain_ordered(), Vec::<i16>::new());
}

#[test]
fn base64_matches_rfc4648_test_vectors() {
    let vectors = [
        ("", ""),
        ("f", "Zg=="),
        ("fo", "Zm8="),
        ("foo", "Zm9v"),
        ("foob", "Zm9vYg=="),
        ("fooba", "Zm9vYmE="),
        ("foobar", "Zm9vYmFy"),
    ];

    for (raw, expected) in vectors {
        let encoded = encode_base64(raw.as_bytes());
        assert_eq!(encoded, expected, "encode failed for {raw:?}");
        let decoded = decode_base64(expected).expect("decode should succeed");
        assert_eq!(decoded, raw.as_bytes(), "decode failed for {expected:?}");
    }

    assert!(decode_base64("abc").is_err());
    assert!(decode_base64("ab=c").is_err());
    assert!(decode_base64("ab==abcd").is_err());
    assert!(decode_base64("ab$d").is_err());
}

#[test]
fn pcm16_base64_round_trips_accurately() {
    let samples = vec![i16::MIN, -12345, -1, 0, 1, 12345, i16::MAX, 42];
    let le_bytes = pcm16_to_le_bytes(&samples);
    assert_eq!(le_bytes.len(), samples.len() * 2);
    assert_eq!(le_bytes_to_pcm16(&le_bytes).unwrap(), samples);
    assert!(le_bytes_to_pcm16(&[0, 1, 2]).is_err());

    let encoded = encode_pcm16_base64(&samples);
    let decoded_bytes = decode_base64(&encoded).unwrap();
    let decoded_samples = le_bytes_to_pcm16(&decoded_bytes).unwrap();
    assert_eq!(decoded_samples, samples);
}

#[test]
fn energy_vad_distinguishes_silence_noise_and_speech() {
    let mut vad = EnergyVad::with_defaults();

    let silence = silence_frame(FRAME_SAMPLES);
    assert!(vad.speech_probability(&silence) < 0.1);
    assert!(!vad.is_speech(&silence));

    let speech = speech_like_frame(FRAME_SAMPLES, 9_000, SAMPLE_RATE, 0);
    assert!(compute_rms(&speech) > 0.1);
    let zcr = compute_zcr(&speech);
    assert!((0.01..=0.4).contains(&zcr), "unexpected speech ZCR: {zcr}");
    assert!(vad.speech_probability(&speech) > 0.6);
    assert!(vad.is_speech(&speech));

    // Hangover holds speech for configured frames after energy drops.
    assert!(vad.is_speech(&silence)); // hangover 1
    assert!(vad.is_speech(&silence)); // hangover 2
    assert!(!vad.is_speech(&silence)); // drops back to silence

    // Reset clears adaptive state and hysteresis.
    vad.reset();
    let initial_floor = vad.noise_floor();
    let steady_low_noise = noise_frame(FRAME_SAMPLES, 420, 7);
    for _ in 0..25 {
        let _ = vad.is_speech(&steady_low_noise);
    }
    assert!(
        vad.noise_floor() > initial_floor,
        "noise floor should adapt upward under steady low noise"
    );
    assert!(
        vad.noise_floor() <= vad.config().max_noise_floor,
        "noise floor must remain capped"
    );
}

#[test]
fn energy_vad_zcr_gate_penalizes_dc_and_extreme_static() {
    let mut vad = EnergyVad::new(EnergyVadConfig {
        energy_threshold: 0.02,
        ..Default::default()
    });

    let dc = vec![4_000i16; FRAME_SAMPLES];
    assert_eq!(compute_zcr(&dc), 0.0);
    let dc_prob = vad.speech_probability(&dc);

    let alternating_static: Vec<i16> = (0..FRAME_SAMPLES)
        .map(|i| if i % 2 == 0 { 4_000 } else { -4_000 })
        .collect();
    assert!(compute_zcr(&alternating_static) > 0.99);
    let static_prob = vad.speech_probability(&alternating_static);

    let speech = speech_like_frame(FRAME_SAMPLES, 4_000, SAMPLE_RATE, 0);
    let speech_prob = vad.speech_probability(&speech);

    assert!(speech_prob > dc_prob);
    assert!(speech_prob > static_prob);
}

#[test]
fn fallback_and_mock_wake_engines_behave_safely() {
    let mut none_fallback = FallbackWakeEngine::default();
    assert!(!none_fallback.model_available());
    assert!(!none_fallback.is_onnx_loaded());
    assert!(none_fallback.detect(&silence_frame(FRAME_SAMPLES)).unwrap().is_none());

    let missing = FallbackWakeEngine::new(
        Some(std::path::PathBuf::from("/nonexistent/path/hey_mana.onnx")),
        "hey_mana",
    );
    assert!(!missing.model_available());
    assert!(missing.status_message().contains("not found"));

    let mut mock_energy = MockWakeEngine::on_energy_threshold("hey_mana", 0.95, 0.1, 2);
    assert!(mock_energy.detect(&silence_frame(FRAME_SAMPLES)).unwrap().is_none());
    let loud = sine_wave_frame(FRAME_SAMPLES, 440.0, 12_000, SAMPLE_RATE, 0);
    let hit = mock_energy.detect(&loud).unwrap().expect("should trigger on loud frame");
    assert_eq!(hit.wake_word, "hey_mana");
    assert!((hit.confidence - 0.95).abs() < 1e-5);
    // Cooldown suppresses next 2 frames
    assert!(mock_energy.detect(&loud).unwrap().is_none());
    assert!(mock_energy.detect(&loud).unwrap().is_none());
    assert!(mock_energy.detect(&loud).unwrap().is_some());
}

#[test]
fn list_input_devices_returns_valid_entries_gracefully() {
    let devices = list_input_devices();
    assert!(!devices.is_empty());
    assert!(devices.iter().all(|d| !d.id.is_empty() && !d.name.is_empty()));
}

#[test]
fn subprocess_source_rejects_zero_config() {
    let err = SubprocessAudioSource::start(CaptureBackend::Auto, None, 0, FRAME_SAMPLES);
    assert!(err.is_err());
    let err = SubprocessAudioSource::start(CaptureBackend::Auto, None, SAMPLE_RATE, 0);
    assert!(err.is_err());
}

#[test]
fn pipeline_end_to_end_preserves_preroll_and_emits_valid_base64_pcm() {
    // Use distinctive sentinel values in the pre-roll frame so we can prove preservation.
    let pre_roll_0: Vec<i16> = (0..FRAME_SAMPLES).map(|i| (i % 7) as i16 + 11).collect();
    let wake_frame = sine_wave_frame(FRAME_SAMPLES, 500.0, 6_000, SAMPLE_RATE, 0);
    let speech_1 = speech_like_frame(FRAME_SAMPLES, 10_000, SAMPLE_RATE, 0);
    let speech_2 = speech_like_frame(FRAME_SAMPLES, 10_000, SAMPLE_RATE, FRAME_SAMPLES);
    let silence_1 = silence_frame(FRAME_SAMPLES);
    let silence_2 = silence_frame(FRAME_SAMPLES);
    let silence_3 = silence_frame(FRAME_SAMPLES);
    let silence_4 = silence_frame(FRAME_SAMPLES);

    let frames = vec![
        pre_roll_0.clone(),
        wake_frame.clone(),
        speech_1.clone(),
        speech_2.clone(),
        silence_1,
        silence_2,
        silence_3,
        silence_4,
    ];

    let source = MockAudioSource::from_frames(frames);
    let vad = EnergyVad::new(EnergyVadConfig {
        speech_hangover_frames: 0, // deterministic silence end
        ..Default::default()
    });
    let wake = MockWakeEngine::on_frame_indices("hey_mana", 0.91, [1]);
    let config = PipelineConfig {
        sample_rate: SAMPLE_RATE,
        frame_samples: FRAME_SAMPLES,
        pre_roll_ms: 160,        // 2 frames (pre_roll_0 + wake_frame)
        start_timeout_ms: 1_000,
        silence_end_ms: 240,     // 3 frames of silence ends utterance
        max_utterance_ms: 5_000,
    };

    let mut pipeline = AudioPipeline::new(source, vad, wake, config);
    assert_eq!(pipeline.state(), PipelineState::Idle);
    assert!(pipeline.poll().unwrap().is_none());

    pipeline.start();
    assert_eq!(pipeline.state(), PipelineState::WaitingForWake);

    // Frame 0 goes into pre-roll, no wake yet
    assert!(pipeline.poll().unwrap().is_none());
    assert_eq!(pipeline.pre_roll_len(), FRAME_SAMPLES);

    // Frame 1 triggers wake and transitions to RecordingUtterance
    let wake_evt = pipeline.poll().unwrap().expect("expected WakeDetected");
    match wake_evt {
        PipelineEvent::WakeDetected(det) => {
            assert_eq!(det.wake_word, "hey_mana");
            assert!((det.confidence - 0.91).abs() < 1e-5);
        }
        other => panic!("unexpected event: {other:?}"),
    }
    assert_eq!(pipeline.state(), PipelineState::RecordingUtterance);

    // Remaining frames capture speech and end on 3 consecutive silence frames.
    let utt_evt = pipeline.next_event().unwrap();
    match utt_evt {
        PipelineEvent::UtteranceCaptured {
            samples,
            pcm_base64,
            duration_ms,
        } => {
            // Expected: pre_roll_0 + wake_frame + speech_1 + speech_2 + 3 silence frames = 7 frames
            assert_eq!(samples.len(), 7 * FRAME_SAMPLES);
            assert_eq!(&samples[..FRAME_SAMPLES], pre_roll_0.as_slice());
            assert_eq!(&samples[FRAME_SAMPLES..2 * FRAME_SAMPLES], wake_frame.as_slice());
            assert_eq!(&samples[2 * FRAME_SAMPLES..3 * FRAME_SAMPLES], speech_1.as_slice());
            assert_eq!(&samples[3 * FRAME_SAMPLES..4 * FRAME_SAMPLES], speech_2.as_slice());
            assert_eq!(duration_ms, 560);

            let decoded = le_bytes_to_pcm16(&decode_base64(&pcm_base64).unwrap()).unwrap();
            assert_eq!(decoded, samples);
        }
        other => panic!("unexpected event: {other:?}"),
    }
    assert_eq!(pipeline.state(), PipelineState::WaitingForWake);
}

#[test]
fn pipeline_emits_utterance_timeout_when_no_speech_starts() {
    let frames = vec![
        silence_frame(FRAME_SAMPLES), // frame 0: triggers wake
        silence_frame(FRAME_SAMPLES), // 80ms wait
        silence_frame(FRAME_SAMPLES), // 160ms wait
        silence_frame(FRAME_SAMPLES), // 240ms wait -> timeout
    ];

    let source = MockAudioSource::from_frames(frames);
    let vad = EnergyVad::with_defaults();
    let wake = MockWakeEngine::on_frame_indices("hey_mana", 0.88, [0]);
    let config = PipelineConfig {
        sample_rate: SAMPLE_RATE,
        frame_samples: FRAME_SAMPLES,
        pre_roll_ms: 80,
        start_timeout_ms: 240,
        silence_end_ms: 400,
        max_utterance_ms: 5_000,
    };

    let mut pipeline = AudioPipeline::new(source, vad, wake, config);
    pipeline.start();

    assert!(matches!(
        pipeline.next_event().unwrap(),
        PipelineEvent::WakeDetected(_)
    ));

    match pipeline.next_event().unwrap() {
        PipelineEvent::UtteranceTimeout { waited_ms } => assert_eq!(waited_ms, 240),
        other => panic!("expected UtteranceTimeout, got {other:?}"),
    }
    assert_eq!(pipeline.state(), PipelineState::WaitingForWake);
}

#[test]
fn pipeline_truncates_utterance_at_max_duration() {
    let mut frames = vec![silence_frame(FRAME_SAMPLES)]; // frame 0: wake
    for i in 0..8 {
        frames.push(speech_like_frame(
            FRAME_SAMPLES,
            10_000,
            SAMPLE_RATE,
            i * FRAME_SAMPLES,
        ));
    }

    let source = MockAudioSource::from_frames(frames);
    let vad = EnergyVad::with_defaults();
    let wake = MockWakeEngine::on_frame_indices("hey_mana", 0.99, [0]);
    let config = PipelineConfig {
        sample_rate: SAMPLE_RATE,
        frame_samples: FRAME_SAMPLES,
        pre_roll_ms: 80,     // 1 frame
        start_timeout_ms: 2_000,
        silence_end_ms: 2_000,
        max_utterance_ms: 320, // 4 frames max total (5120 samples)
    };

    let mut pipeline = AudioPipeline::new(source, vad, wake, config);
    pipeline.start();

    assert!(matches!(
        pipeline.next_event().unwrap(),
        PipelineEvent::WakeDetected(_)
    ));

    match pipeline.next_event().unwrap() {
        PipelineEvent::UtteranceCaptured {
            samples,
            pcm_base64,
            duration_ms,
        } => {
            assert_eq!(samples.len(), 4 * FRAME_SAMPLES);
            assert_eq!(duration_ms, 320);
            let decoded = le_bytes_to_pcm16(&decode_base64(&pcm_base64).unwrap()).unwrap();
            assert_eq!(decoded.len(), samples.len());
        }
        other => panic!("expected truncated UtteranceCaptured, got {other:?}"),
    }
    assert_eq!(pipeline.state(), PipelineState::WaitingForWake);
}

#[test]
fn pipeline_flushes_active_speech_on_eof() {
    let frames = vec![
        silence_frame(FRAME_SAMPLES), // frame 0: wake
        speech_like_frame(FRAME_SAMPLES, 9_500, SAMPLE_RATE, 0),
        speech_like_frame(FRAME_SAMPLES, 9_500, SAMPLE_RATE, FRAME_SAMPLES),
    ];

    let source = MockAudioSource::from_frames(frames);
    let vad = EnergyVad::with_defaults();
    let wake = MockWakeEngine::on_frame_indices("hey_mana", 0.9, [0]);
    let config = PipelineConfig {
        pre_roll_ms: 80,
        silence_end_ms: 5_000,
        max_utterance_ms: 10_000,
        ..Default::default()
    };

    let mut pipeline = AudioPipeline::new(source, vad, wake, config);
    pipeline.start();

    assert!(matches!(
        pipeline.next_event().unwrap(),
        PipelineEvent::WakeDetected(_)
    ));
    match pipeline.next_event().unwrap() {
        PipelineEvent::UtteranceCaptured {
            samples,
            duration_ms,
            ..
        } => {
            assert_eq!(samples.len(), 3 * FRAME_SAMPLES);
            assert_eq!(duration_ms, 240);
        }
        other => panic!("expected flushed utterance on EOF, got {other:?}"),
    }
    assert_eq!(pipeline.next_event().unwrap(), PipelineEvent::EndOfStream);
    assert_eq!(pipeline.state(), PipelineState::Idle);
}
