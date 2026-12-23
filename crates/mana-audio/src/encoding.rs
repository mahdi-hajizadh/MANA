//! Pure-Rust RFC 4648 base64 and PCM16 little-endian helpers (zero extra crate deps).

use crate::error::AudioError;

const B64_TABLE: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";

/// Converts signed 16-bit PCM samples into little-endian raw bytes (`pcm_s16le`).
pub fn pcm16_to_le_bytes(samples: &[i16]) -> Vec<u8> {
    let mut out = Vec::with_capacity(samples.len() * 2);
    for &sample in samples {
        out.extend_from_slice(&sample.to_le_bytes());
    }
    out
}

/// Converts little-endian raw bytes (`pcm_s16le`) back into signed 16-bit PCM samples.
pub fn le_bytes_to_pcm16(bytes: &[u8]) -> Result<Vec<i16>, AudioError> {
    if !bytes.len().is_multiple_of(2) {
        return Err(AudioError::Encoding(format!(
            "PCM16 byte length must be even, got {}",
            bytes.len()
        )));
    }
    let mut samples = Vec::with_capacity(bytes.len() / 2);
    for &chunk in bytes.as_chunks::<2>().0 {
        samples.push(i16::from_le_bytes(chunk));
    }
    Ok(samples)
}

/// Encodes arbitrary bytes using standard RFC 4648 base64 (with `=` padding, no line wraps).
pub fn encode_base64(input: &[u8]) -> String {
    if input.is_empty() {
        return String::new();
    }

    let out_len = input.len().div_ceil(3) * 4;
    let mut out = String::with_capacity(out_len);

    for chunk in input.chunks(3) {
        let b0 = u32::from(chunk[0]);
        let b1 = if chunk.len() > 1 {
            u32::from(chunk[1])
        } else {
            0
        };
        let b2 = if chunk.len() > 2 {
            u32::from(chunk[2])
        } else {
            0
        };

        let triple = (b0 << 16) | (b1 << 8) | b2;

        out.push(B64_TABLE[((triple >> 18) & 0x3F) as usize] as char);
        out.push(B64_TABLE[((triple >> 12) & 0x3F) as usize] as char);

        if chunk.len() > 1 {
            out.push(B64_TABLE[((triple >> 6) & 0x3F) as usize] as char);
        } else {
            out.push('=');
        }

        if chunk.len() > 2 {
            out.push(B64_TABLE[(triple & 0x3F) as usize] as char);
        } else {
            out.push('=');
        }
    }

    out
}

/// Decodes a standard RFC 4648 base64 string (with `=` padding).
pub fn decode_base64(input: &str) -> Result<Vec<u8>, AudioError> {
    if input.is_empty() {
        return Ok(Vec::new());
    }

    let bytes = input.as_bytes();
    if !bytes.len().is_multiple_of(4) {
        return Err(AudioError::Encoding(format!(
            "base64 input length must be a multiple of 4, got {}",
            bytes.len()
        )));
    }

    let mut out = Vec::with_capacity((bytes.len() / 4) * 3);
    let total_chunks = bytes.len() / 4;

    for (idx, chunk) in bytes.as_chunks::<4>().0.iter().enumerate() {
        let is_last = idx + 1 == total_chunks;
        let pad_count = match (chunk[2] == b'=', chunk[3] == b'=') {
            (false, false) => 0,
            (false, true) => 1,
            (true, true) => 2,
            (true, false) => {
                return Err(AudioError::Encoding(
                    "invalid base64 padding sequence".to_string(),
                ));
            }
        };

        if pad_count > 0 && !is_last {
            return Err(AudioError::Encoding(
                "base64 padding is only valid in the final quantum".to_string(),
            ));
        }

        let v0 = decode_b64_char(chunk[0])?;
        let v1 = decode_b64_char(chunk[1])?;
        let v2 = if pad_count == 2 {
            0
        } else {
            decode_b64_char(chunk[2])?
        };
        let v3 = if pad_count >= 1 {
            0
        } else {
            decode_b64_char(chunk[3])?
        };

        let triple = (u32::from(v0) << 18)
            | (u32::from(v1) << 12)
            | (u32::from(v2) << 6)
            | u32::from(v3);

        out.push(((triple >> 16) & 0xFF) as u8);
        if pad_count < 2 {
            out.push(((triple >> 8) & 0xFF) as u8);
        }
        if pad_count == 0 {
            out.push((triple & 0xFF) as u8);
        }
    }

    Ok(out)
}

/// Encodes signed 16-bit PCM samples as base64-wrapped little-endian bytes (`pcm_s16le`).
pub fn encode_pcm16_base64(samples: &[i16]) -> String {
    let bytes = pcm16_to_le_bytes(samples);
    encode_base64(&bytes)
}

fn decode_b64_char(c: u8) -> Result<u8, AudioError> {
    match c {
        b'A'..=b'Z' => Ok(c - b'A'),
        b'a'..=b'z' => Ok(c - b'a' + 26),
        b'0'..=b'9' => Ok(c - b'0' + 52),
        b'+' => Ok(62),
        b'/' => Ok(63),
        _ => Err(AudioError::Encoding(format!(
            "invalid base64 character: 0x{c:02x}"
        ))),
    }
}
