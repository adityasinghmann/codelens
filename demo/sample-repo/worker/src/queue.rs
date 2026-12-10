use std::collections::{HashMap, VecDeque};
use std::time::{Duration, Instant};

pub struct Job {
    pub id: u64,
    pub kind: String,
    pub payload: String,
    pub attempts: u32,
}

impl Job {
    pub fn new(kind: &str, payload: &str) -> Self {
        Job { id: 0, kind: kind.to_string(), payload: payload.to_string(), attempts: 0 }
    }
}

/// An in-memory job queue with a visibility timeout: a job popped but not
/// acknowledged in time becomes visible again so another worker can retry it.
pub struct JobQueue {
    ready: VecDeque<Job>,
    in_flight: HashMap<u64, (Job, Instant)>,
    visibility: Duration,
    next_id: u64,
}

impl JobQueue {
    pub fn new(visibility: Duration) -> Self {
        JobQueue { ready: VecDeque::new(), in_flight: HashMap::new(), visibility, next_id: 1 }
    }

    pub fn push(&mut self, mut job: Job) -> u64 {
        job.id = self.next_id;
        self.next_id += 1;
        let id = job.id;
        self.ready.push_back(job);
        id
    }

    /// Take the next job, first returning any whose visibility timeout expired.
    pub fn pop(&mut self) -> Option<Job> {
        let now = Instant::now();
        let expired: Vec<u64> = self.in_flight.iter()
            .filter(|(_, (_, since))| now.duration_since(*since) > self.visibility)
            .map(|(id, _)| *id)
            .collect();
        for id in expired {
            if let Some((job, _)) = self.in_flight.remove(&id) {
                self.ready.push_back(job);
            }
        }
        let mut job = self.ready.pop_front()?;
        job.attempts += 1;
        let copy = Job { id: job.id, kind: job.kind.clone(), payload: job.payload.clone(), attempts: job.attempts };
        self.in_flight.insert(job.id, (job, now));
        Some(copy)
    }

    pub fn ack(&mut self, id: u64) {
        self.in_flight.remove(&id);
    }

    /// Put a failed job back at the end of the queue for another attempt.
    pub fn nack(&mut self, id: u64) {
        if let Some((job, _)) = self.in_flight.remove(&id) {
            self.ready.push_back(job);
        }
    }
}
