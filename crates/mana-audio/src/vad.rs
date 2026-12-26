//! Voice Activity Detection (VAD) trait and adaptive energy/ZCR implementation.

/// Voice Activity Detector evaluating mono PCM `i16` frames.
pub trait VadEngine: Send {
    /// Returns `true` if the frame contains speech (including any hysteresis state).
    fn is_speech(&mut self, frame: &[i16]) -> bool;

    /// Returns a normalized speech probability estimate in `[0.0, 1.0]`.
    fn speech_probability(&mut self, frame: &[i16]) -> f32;

    /// Resets internal adaptive state and hysteresis counters.
    fn reset(&mut self);

    /// Returns the active normalized RMS energy threshold (`[0.0, 1.0]`) used for speech
    /// detection, if the detector is energy-based.
    fn energy_threshold(&self) -> Option<f32> {
        None
    }
}

impl VadEngine for Box<dyn VadEngine> {
    fn is_speech(&mut self, frame: &[i16]) -> bool {
        (**self).is_speech(frame)
    }

    fn speech_probability(&mut self, frame: &[i16]) -> f32 {
        (**self).speech_probability(frame)
    }

    fn reset(&mut self) {
        (**self).reset()
    }

    fn energy_threshold(&self) -> Option<f32> {
        (**self).energy_threshold()
    }
}

/// Configuration parameters for [`EnergyVad`].
#[derive(Debug, Clone)]
pub struct EnergyVadConfig {
    /// Minimum normalized RMS energy (`[0.0, 1.0]`) considered speech-like.
    pub energy_threshold: f32,
    /// Required ratio above the adaptive background noise floor.
    pub noise_multiplier: f32,
    /// Lower bound on zero-crossing rate (`[0.0, 1.0]`) for natural speech.
    pub min_zcr: f32,
    /// Upper bound on zero-crossing rate (`[0.0, 1.0]`) to suppress high-frequency hiss/clicks.
    pub max_zcr: f32,
    /// Exponential moving average smoothing factor for adapting the noise floor on non-speech frames.
    pub noise_adapt_rate: f32,
    /// Initial background noise floor estimate in normalized RMS.
    pub initial_noise_floor: f32,
    /// Upper cap on the adaptive noise floor so sustained noise cannot permanently silence VAD.
    pub max_noise_floor: f32,
    /// Consecutive active frames required before switching from silence to speech.
    pub speech_onset_frames: usize,
    /// Frames to keep reporting speech after energy drops below threshold (hysteresis).
    pub speech_hangover_frames: usize,
    /// Probability threshold at which a frame is classified as active speech.
    pub speech_prob_threshold: f32,
}

impl Default for EnergyVadConfig {
    fn default() -> Self {
        Self {
            energy_threshold: 0.018,
            noise_multiplier: 2.5,
            min_zcr: 0.005,
            max_zcr: 0.55,
            noise_adapt_rate: 0.05,
            initial_noise_floor: 0.004,
            max_noise_floor: 0.06,
            speech_onset_frames: 1,
            speech_hangover_frames: 2,
            speech_prob_threshold: 0.5,
        }
    }
}

/// Low-CPU Voice Activity Detector combining RMS energy, zero-crossing rate,
/// adaptive noise floor estimation, and onset/hangover hysteresis.
#[derive(Debug, Clone)]
pub struct EnergyVad {
    config: EnergyVadConfig,
    noise_floor: f32,
    in_speech: bool,
    onset_count: usize,
    hangover_remaining: usize,
}

impl EnergyVad {
    /// Creates an [`EnergyVad`] with the provided configuration.
    pub fn new(config: EnergyVadConfig) -> Self {
        let initial = config.initial_noise_floor.clamp(0.0, config.max_noise_floor);
        Self {
            config,
            noise_floor: initial,
            in_speech: false,
            onset_count: 0,
            hangover_remaining: 0,
        }
    }

    /// Creates an [`EnergyVad`] with tuned default parameters for 16 kHz PCM.
    pub fn with_defaults() -> Self {
        Self::new(EnergyVadConfig::default())
    }

    /// Current estimated background noise floor in normalized RMS (`[0.0, 1.0]`).
    pub fn noise_floor(&self) -> f32 {
        self.noise_floor
    }

    /// Returns a reference to the active configuration.
    pub fn config(&self) -> &EnergyVadConfig {
        &self.config
    }

    fn evaluate_raw_probability(&self, rms: f32, zcr: f32) -> f32 {
        let dynamic_threshold = self
            .config
            .energy_threshold
            .max(self.noise_floor * self.config.noise_multiplier);

        if dynamic_threshold <= f32::EPSILON {
            return 0.0;
        }

        // Energy factor: reaches 0.5 at threshold, smoothly saturates toward 1.0 above threshold.
        let energy_ratio = rms / dynamic_threshold;
        let energy_prob = (energy_ratio / (energy_ratio + 1.0)).clamp(0.0, 1.0);

        // Soft ZCR gate: penalizes DC offset / constant hum (< min_zcr) and harsh static (> max_zcr).
        let zcr_weight = if zcr >= self.config.min_zcr && zcr <= self.config.max_zcr {
            1.0
        } else if zcr < self.config.min_zcr {
            0.4
        } else {
            0.25
        };

        (energy_prob * zcr_weight).clamp(0.0, 1.0)
    }

    fn update_noise_floor(&mut self, rms: f32) {
        let alpha = self.config.noise_adapt_rate.clamp(0.0, 1.0);
        let updated = self.noise_floor * (1.0 - alpha) + rms * alpha;
        self.noise_floor = updated.clamp(0.0, self.config.max_noise_floor);
    }
}

impl Default for EnergyVad {
    fn default() -> Self {
        Self::with_defaults()
    }
}

impl VadEngine for EnergyVad {
    fn speech_probability(&mut self, frame: &[i16]) -> f32 {
        if frame.is_empty() {
            return 0.0;
        }
        let rms = compute_rms(frame);
        let zcr = compute_zcr(frame);
        let prob = self.evaluate_raw_probability(rms, zcr);

        if prob < self.config.speech_prob_threshold {
            self.update_noise_floor(rms);
        }

        prob
    }

    fn is_speech(&mut self, frame: &[i16]) -> bool {
        let prob = self.speech_probability(frame);
        let raw_active = prob >= self.config.speech_prob_threshold;

        if raw_active {
            self.onset_count = self.onset_count.saturating_add(1);
            if self.onset_count >= self.config.speech_onset_frames.max(1) {
                self.in_speech = true;
                self.hangover_remaining = self.config.speech_hangover_frames;
            }
        } else {
            self.onset_count = 0;
            if self.in_speech {
                if self.hangover_remaining > 0 {
                    self.hangover_remaining -= 1;
                } else {
                    self.in_speech = false;
                }
            }
        }

        self.in_speech
    }

    fn reset(&mut self) {
        self.noise_floor = self
            .config
            .initial_noise_floor
            .clamp(0.0, self.config.max_noise_floor);
        self.in_speech = false;
        self.onset_count = 0;
        self.hangover_remaining = 0;
    }

    fn energy_threshold(&self) -> Option<f32> {
        Some(
            self.config
                .energy_threshold
                .max(self.noise_floor * self.config.noise_multiplier),
        )
    }
}

/// Computes normalized root-mean-square amplitude in `[0.0, 1.0]` for PCM `i16` samples.
pub fn compute_rms(frame: &[i16]) -> f32 {
    if frame.is_empty() {
        return 0.0;
    }
    let sum_sq: f64 = frame
        .iter()
        .map(|&s| {
            let norm = f64::from(s) / 32_768.0;
            norm * norm
        })
        .sum();
    (sum_sq / frame.len() as f64).sqrt() as f32
}

/// Computes the zero-crossing rate in `[0.0, 1.0]` for PCM `i16` samples.
pub fn compute_zcr(frame: &[i16]) -> f32 {
    if frame.len() < 2 {
        return 0.0;
    }
    let crossings = frame
        .windows(2)
        .filter(|w| (w[0] >= 0 && w[1] < 0) || (w[0] < 0 && w[1] >= 0))
        .count();
    crossings as f32 / (frame.len() - 1) as f32
}
