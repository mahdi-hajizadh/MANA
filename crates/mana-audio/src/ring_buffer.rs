//! Fixed-capacity PCM `i16` ring buffer for pre-roll audio retention.

/// Fixed-capacity FIFO circular buffer storing the most recent `i16` PCM samples.
///
/// When capacity is exceeded, the oldest samples are silently overwritten so memory
/// usage stays strictly bounded.
#[derive(Debug, Clone)]
pub struct PcmRingBuffer {
    buf: Vec<i16>,
    head: usize, // next write index
    len: usize,
}

impl PcmRingBuffer {
    /// Creates a ring buffer holding at most `capacity` samples.
    pub fn new(capacity: usize) -> Self {
        Self {
            buf: vec![0; capacity],
            head: 0,
            len: 0,
        }
    }

    /// Creates a ring buffer sized for `duration_ms` at `sample_rate` Hz.
    pub fn from_duration_ms(duration_ms: u64, sample_rate: u32) -> Self {
        let cap = ((duration_ms.saturating_mul(u64::from(sample_rate))) / 1000) as usize;
        Self::new(cap)
    }

    /// Maximum number of samples the buffer can hold.
    pub fn capacity(&self) -> usize {
        self.buf.len()
    }

    /// Current number of stored samples.
    pub fn len(&self) -> usize {
        self.len
    }

    /// Returns `true` if no samples are stored.
    pub fn is_empty(&self) -> bool {
        self.len == 0
    }

    /// Returns `true` if the buffer has reached full capacity.
    pub fn is_full(&self) -> bool {
        self.len == self.buf.len() && !self.buf.is_empty()
    }

    /// Pushes a single sample, overwriting the oldest sample if full.
    pub fn push(&mut self, sample: i16) {
        let cap = self.buf.len();
        if cap == 0 {
            return;
        }
        self.buf[self.head] = sample;
        self.head = (self.head + 1) % cap;
        if self.len < cap {
            self.len += 1;
        }
    }

    /// Pushes a slice of samples, retaining only the trailing `capacity` samples on overflow.
    pub fn push_slice(&mut self, samples: &[i16]) {
        let cap = self.buf.len();
        if cap == 0 || samples.is_empty() {
            return;
        }

        // If the slice itself fills or exceeds capacity, copy only the tail cleanly.
        if samples.len() >= cap {
            let tail = &samples[samples.len() - cap..];
            self.buf.copy_from_slice(tail);
            self.head = 0;
            self.len = cap;
            return;
        }

        let first_part = (cap - self.head).min(samples.len());
        self.buf[self.head..self.head + first_part].copy_from_slice(&samples[..first_part]);
        let remaining = samples.len() - first_part;
        if remaining > 0 {
            self.buf[..remaining].copy_from_slice(&samples[first_part..]);
        }

        self.head = (self.head + samples.len()) % cap;
        self.len = (self.len + samples.len()).min(cap);
    }

    /// Returns all buffered samples ordered from oldest to newest without modifying the buffer.
    pub fn snapshot(&self) -> Vec<i16> {
        self.last_n(self.len)
    }

    /// Returns the most recent `n` samples ordered from oldest to newest.
    pub fn last_n(&self, n: usize) -> Vec<i16> {
        let count = n.min(self.len);
        if count == 0 {
            return Vec::new();
        }
        let cap = self.buf.len();
        let start = (self.head + cap - count) % cap;
        let mut out = Vec::with_capacity(count);
        let first_part = (cap - start).min(count);
        out.extend_from_slice(&self.buf[start..start + first_part]);
        let remaining = count - first_part;
        if remaining > 0 {
            out.extend_from_slice(&self.buf[..remaining]);
        }
        out
    }

    /// Extracts all buffered samples in chronological order and empties the buffer.
    pub fn drain_ordered(&mut self) -> Vec<i16> {
        let out = self.snapshot();
        self.clear();
        out
    }

    /// Discards all buffered samples without deallocating.
    pub fn clear(&mut self) {
        self.head = 0;
        self.len = 0;
    }
}
