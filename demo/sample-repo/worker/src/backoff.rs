use std::time::Duration;

/// Delay before retrying a failed job: doubles each attempt, capped at one minute.
pub fn exponential_backoff(attempt: u32) -> Duration {
    let millis = 250u64.saturating_mul(1u64 << attempt.min(16));
    Duration::from_millis(millis.min(60_000))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn doubles_then_caps() {
        assert_eq!(exponential_backoff(0), Duration::from_millis(250));
        assert_eq!(exponential_backoff(2), Duration::from_millis(1000));
        assert_eq!(exponential_backoff(30), Duration::from_millis(60_000));
    }
}
