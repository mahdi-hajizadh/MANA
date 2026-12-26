use mana_audio::{
    compute_rms, compute_zcr, decode_base64, encode_base64, encode_pcm16_base64,
    le_bytes_to_pcm16, list_input_devices, noise_frame, pcm16_to_le_bytes, silence_frame,
    sine_wave_frame, speech_like_frame, AssistantActivity, AudioPipeline, BargeInConfig,
    CaptureBackend, EnergyVad, EnergyVadConfig, FallbackWakeEngine, KillSwitchConfig,
    KillSwitchDetector, MockAudioSource, MockWakeEngine, PcmRingBuffer, PipelineConfig,
    PipelineEvent, PipelineState, SubprocessAudioSource, VadEngine, WakeWordEngine, CHANNELS,
    FRAME_SAMPLES, SAMPLE_RATE,
};
use std::time::{Duration, Instant};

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
        ..Default::default()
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
        ..Default::default()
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

#[test]
fn barge_in_fires_during_speaking_after_grace_and_captures_interrupting_utterance() {
    let loud_1 = speech_like_frame(FRAME_SAMPLES, 9_000, SAMPLE_RATE, 0);
    let loud_2 = speech_like_frame(FRAME_SAMPLES, 11_000, SAMPLE_RATE, FRAME_SAMPLES);
    let silence = silence_frame(FRAME_SAMPLES);
    let expected_peak = compute_rms(&loud_1).max(compute_rms(&loud_2));

    let frames = vec![
        loud_1.clone(), // frame 0: suppressed (grace 0..160ms)
        loud_2.clone(), // frame 1: suppressed (grace 80..160ms)
        loud_1.clone(), // frame 2: speech 1/2
        loud_2.clone(), // frame 3: speech 2/2 -> BargeInDetected
        silence.clone(), // frame 4: trailing silence 1/2
        silence.clone(), // frame 5: trailing silence 2/2 -> UtteranceCaptured
    ];

    let source = MockAudioSource::from_frames(frames);
    let vad = EnergyVad::new(EnergyVadConfig {
        speech_hangover_frames: 0,
        ..Default::default()
    });
    let wake = MockWakeEngine::on_energy_threshold("hey_mana", 0.99, 0.01, 0);
    let config = PipelineConfig {
        pre_roll_ms: 160,    // 2 frames -> keeps loud_1 + loud_2 that triggered barge-in
        silence_end_ms: 160, // 2 silence frames end utterance
        barge_in: BargeInConfig {
            enabled: true,
            energy_multiplier: 2.5,
            min_speech_frames: 2,
            grace_ms: 160,
            cooldown_ms: 240,
            auto_capture_utterance: true,
            ..Default::default()
        },
        ..Default::default()
    };

    let mut pipeline = AudioPipeline::new(source, vad, wake, config);
    pipeline.start();
    pipeline.set_assistant_speaking(true);
    assert_eq!(pipeline.assistant_activity(), AssistantActivity::Speaking);
    assert!(pipeline.is_barge_in_monitoring());

    // Frame 0 (grace) — repeated set_assistant_speaking(true) must NOT reset grace timer.
    assert!(pipeline.poll().unwrap().is_none());
    pipeline.set_assistant_speaking(true);
    // Frame 1 (grace)
    assert!(pipeline.poll().unwrap().is_none());
    // Frame 2 (first speech frame after grace, still debouncing)
    assert!(pipeline.poll().unwrap().is_none());

    // Frame 3 triggers BargeInDetected (and must NOT be stolen by MockWakeEngine).
    match pipeline.poll().unwrap().expect("expected BargeInDetected") {
        PipelineEvent::BargeInDetected {
            peak_rms,
            speech_frames,
        } => {
            assert_eq!(speech_frames, 2);
            assert!((peak_rms - expected_peak).abs() < 1e-5);
        }
        other => panic!("unexpected event: {other:?}"),
    }
    assert_eq!(pipeline.state(), PipelineState::RecordingUtterance);
    assert_eq!(pipeline.assistant_activity(), AssistantActivity::Listening);

    // Silence frames finish the interrupting utterance and preserve the triggering frames.
    match pipeline.next_event().unwrap() {
        PipelineEvent::UtteranceCaptured {
            samples,
            duration_ms,
            ..
        } => {
            assert_eq!(samples.len(), 4 * FRAME_SAMPLES);
            assert_eq!(&samples[..FRAME_SAMPLES], loud_1.as_slice());
            assert_eq!(&samples[FRAME_SAMPLES..2 * FRAME_SAMPLES], loud_2.as_slice());
            assert_eq!(duration_ms, 320);
        }
        other => panic!("expected UtteranceCaptured, got {other:?}"),
    }
    assert_eq!(pipeline.state(), PipelineState::WaitingForWake);
    assert_eq!(pipeline.assistant_activity(), AssistantActivity::Idle);
}

#[test]
fn barge_in_fires_during_acting_and_speaking_false_does_not_clobber_acting() {
    let speech = speech_like_frame(FRAME_SAMPLES, 10_000, SAMPLE_RATE, 0);
    let frames = vec![speech.clone(), speech.clone(), speech];

    let source = MockAudioSource::from_frames(frames);
    let vad = EnergyVad::with_defaults();
    let wake = FallbackWakeEngine::default();
    let config = PipelineConfig {
        barge_in: BargeInConfig {
            enabled: true,
            min_speech_frames: 2,
            grace_ms: 0,
            cooldown_ms: 0,
            auto_capture_utterance: false,
            ..Default::default()
        },
        ..Default::default()
    };

    let mut pipeline = AudioPipeline::new(source, vad, wake, config);
    pipeline.start();
    pipeline.set_assistant_activity(AssistantActivity::Acting);
    pipeline.set_assistant_speaking(false); // must preserve Acting
    assert_eq!(pipeline.assistant_activity(), AssistantActivity::Acting);
    assert!(pipeline.is_barge_in_monitoring());

    assert!(pipeline.poll().unwrap().is_none());
    match pipeline.poll().unwrap().expect("expected BargeInDetected") {
        PipelineEvent::BargeInDetected {
            peak_rms,
            speech_frames,
        } => {
            assert_eq!(speech_frames, 2);
            assert!(peak_rms > 0.1);
        }
        other => panic!("unexpected event: {other:?}"),
    }
    // With auto_capture_utterance = false, pipeline remains in WaitingForWake and preserves pre-roll.
    assert_eq!(pipeline.state(), PipelineState::WaitingForWake);
    assert_eq!(pipeline.assistant_activity(), AssistantActivity::Idle);
    assert_eq!(pipeline.pre_roll_len(), 2 * FRAME_SAMPLES);
}

#[test]
fn barge_in_rejects_short_clicks_static_dc_and_low_echo() {
    let speech = speech_like_frame(FRAME_SAMPLES, 10_000, SAMPLE_RATE, 0);
    let silence = silence_frame(FRAME_SAMPLES);
    // Low speech-like echo: RMS > base EnergyVad threshold (0.018), but < barge-in (0.018 * 3.0 = 0.054).
    let echo = speech_like_frame(FRAME_SAMPLES, 1_500, SAMPLE_RATE, 0);
    assert!(compute_rms(&echo) > 0.018);
    assert!(compute_rms(&echo) < 0.018 * 3.0);

    let dc = vec![10_000i16; FRAME_SAMPLES];
    let static_click: Vec<i16> = (0..FRAME_SAMPLES)
        .map(|i| if i % 2 == 0 { 10_000 } else { -10_000 })
        .collect();

    let frames = vec![
        // Single speech burst broken by silence (never reaches 3 consecutive frames).
        speech.clone(),
        speech.clone(),
        silence.clone(),
        speech.clone(),
        silence,
        // Speaker echo below stricter threshold.
        echo.clone(),
        echo.clone(),
        echo,
        // Loud DC hum and high-frequency static rejected by VAD probability/ZCR gate.
        dc.clone(),
        dc.clone(),
        dc,
        static_click.clone(),
        static_click.clone(),
        static_click,
    ];

    let source = MockAudioSource::from_frames(frames);
    let vad = EnergyVad::with_defaults();
    let wake = FallbackWakeEngine::default();
    let config = PipelineConfig {
        barge_in: BargeInConfig {
            enabled: true,
            energy_multiplier: 3.0,
            min_speech_frames: 3,
            grace_ms: 0,
            cooldown_ms: 0,
            ..Default::default()
        },
        ..Default::default()
    };

    let mut pipeline = AudioPipeline::new(source, vad, wake, config);
    pipeline.start();
    pipeline.set_assistant_speaking(true);

    for i in 0..14 {
        assert!(
            pipeline.poll().unwrap().is_none(),
            "unexpected barge-in on frame {i}"
        );
    }
    assert_eq!(pipeline.next_event().unwrap(), PipelineEvent::EndOfStream);
}

#[test]
fn barge_in_respects_cooldown_disabled_and_idle_states() {
    let speech = speech_like_frame(FRAME_SAMPLES, 10_000, SAMPLE_RATE, 0);
    let frames = vec![
        speech.clone(), // 0: trigger #1 (min_speech_frames = 1)
        speech.clone(), // 1: cooldown 1/2
        speech.clone(), // 2: cooldown 2/2
        speech,         // 3: trigger #2
    ];

    let source = MockAudioSource::from_frames(frames);
    let vad = EnergyVad::with_defaults();
    let wake = FallbackWakeEngine::default();
    let config = PipelineConfig {
        barge_in: BargeInConfig {
            enabled: true,
            min_speech_frames: 1,
            grace_ms: 0,
            cooldown_ms: 160, // 2 frames
            auto_capture_utterance: false,
            ..Default::default()
        },
        ..Default::default()
    };

    let mut pipeline = AudioPipeline::new(source, vad, wake, config);
    // PipelineState::Idle suppresses everything even if speaking is set.
    pipeline.set_assistant_speaking(true);
    assert!(!pipeline.is_barge_in_monitoring());
    assert!(pipeline.poll().unwrap().is_none());

    pipeline.start();
    // Trigger #1
    assert!(matches!(
        pipeline.poll().unwrap(),
        Some(PipelineEvent::BargeInDetected { .. })
    ));
    // Re-enter Speaking immediately — cooldown must still suppress next 2 frames.
    pipeline.set_assistant_speaking(true);
    assert!(pipeline.poll().unwrap().is_none());
    assert!(pipeline.poll().unwrap().is_none());
    // Frame 3 triggers #2 after cooldown expired.
    assert!(matches!(
        pipeline.poll().unwrap(),
        Some(PipelineEvent::BargeInDetected { .. })
    ));

    // When AssistantActivity::Idle, loud speech never triggers barge-in.
    let source = MockAudioSource::from_frames(vec![speech_like_frame(
        FRAME_SAMPLES,
        10_000,
        SAMPLE_RATE,
        0,
    ); 4]);
    let mut idle_pipeline = AudioPipeline::new(
        source,
        EnergyVad::with_defaults(),
        FallbackWakeEngine::default(),
        PipelineConfig {
            barge_in: BargeInConfig {
                min_speech_frames: 1,
                grace_ms: 0,
                ..Default::default()
            },
            ..Default::default()
        },
    );
    idle_pipeline.start();
    assert!(!idle_pipeline.is_barge_in_monitoring());
    for _ in 0..4 {
        assert!(idle_pipeline.poll().unwrap().is_none());
    }

    // When barge_in.enabled == false, wake detection continues to run during Speaking.
    let source = MockAudioSource::from_frames(vec![speech_like_frame(
        FRAME_SAMPLES,
        10_000,
        SAMPLE_RATE,
        0,
    ); 3]);
    let mut disabled_pipeline = AudioPipeline::new(
        source,
        EnergyVad::with_defaults(),
        MockWakeEngine::on_frame_indices("hey_mana", 0.9, [1]),
        PipelineConfig {
            barge_in: BargeInConfig {
                enabled: false,
                min_speech_frames: 1,
                grace_ms: 0,
                ..Default::default()
            },
            ..Default::default()
        },
    );
    disabled_pipeline.start();
    disabled_pipeline.set_assistant_speaking(true);
    assert!(!disabled_pipeline.is_barge_in_monitoring());
    assert!(disabled_pipeline.poll().unwrap().is_none());
    assert!(matches!(
        disabled_pipeline.poll().unwrap(),
        Some(PipelineEvent::WakeDetected(_))
    ));
}

#[test]
fn kill_switch_detector_handles_double_tap_windows_keys_and_reset() {
    let mut ks = KillSwitchDetector::default();
    assert_eq!(ks.config().window_ms, 800);
    assert!(!ks.has_pending_tap());

    // Single tap does not trigger.
    assert!(!ks.record_tap_at_ms(1_000));
    assert!(ks.has_pending_tap());
    assert!(!ks.is_expired_at_ms(1_800));
    assert!(ks.is_expired_at_ms(1_801));

    // Tap right at boundary (800ms) triggers and resets.
    assert!(ks.record_tap_at_ms(1_800));
    assert!(!ks.has_pending_tap());

    // 3rd rapid tap does NOT immediately re-trigger; 4th tap triggers a fresh double-tap.
    assert!(!ks.record_tap_at_ms(1_900));
    assert!(ks.record_tap_at_ms(2_100));

    // Slow tap (> 800ms) does not trigger, but re-arms the new tap.
    assert!(!ks.record_tap_at_ms(3_000));
    assert!(!ks.record_tap_at_ms(3_801));
    assert!(ks.has_pending_tap());
    assert!(ks.record_tap_at_ms(4_200));

    // Key matching: Escape / esc aliases + unrelated key cancels pending tap.
    assert!(!ks.record_key_at_ms("Esc", 5_000));
    assert!(ks.record_key_at_ms("ESCAPE", 5_300));
    assert!(!ks.record_key_at_ms("Escape", 6_000));
    assert!(!ks.record_key_at_ms("a", 6_100)); // clears pending Esc
    assert!(!ks.has_pending_tap());
    assert!(!ks.record_key_at_ms("Escape", 6_200)); // treated as first tap

    // Bounce suppression via min_interval_ms.
    ks.set_config(KillSwitchConfig {
        key: "F12".to_string(),
        window_ms: 500,
        min_interval_ms: 40,
        enabled: true,
    });
    assert!(!ks.record_key_at_ms("f12", 100));
    assert!(!ks.record_key_at_ms("f12", 120)); // ignored bounce
    assert!(ks.record_key_at_ms("F12", 250)); // triggers against original tap at 100

    // Disabled detector never triggers.
    ks.set_config(KillSwitchConfig {
        enabled: false,
        ..Default::default()
    });
    assert!(!ks.record_tap_at_ms(0));
    assert!(!ks.record_tap_at_ms(100));

    // Deterministic Instant API.
    let mut inst_ks = KillSwitchDetector::with_window_ms(400);
    let t0 = Instant::now();
    assert!(!inst_ks.record_key_at("esc", t0));
    assert!(inst_ks.record_key_at("Escape", t0 + Duration::from_millis(250)));
    assert!(!inst_ks.record_tap_at(t0 + Duration::from_millis(300)));
    assert!(!inst_ks.record_tap_at(t0 + Duration::from_millis(900)));
}
