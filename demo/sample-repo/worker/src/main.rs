mod backoff;
mod jobs;
mod queue;

use std::time::Duration;

fn main() {
    let mut q = queue::JobQueue::new(Duration::from_secs(30));
    q.push(queue::Job::new("resize", "uploads/cat.png"));
    while let Some(job) = q.pop() {
        let result = match job.kind.as_str() {
            "resize" => jobs::resize::resize_image(&job.payload, 512),
            "invoice" => jobs::invoice::generate_invoice_pdf(&job.payload),
            other => Err(format!("unknown job kind {other}")),
        };
        match result {
            Ok(_) => q.ack(job.id),
            Err(e) => {
                eprintln!("job {} failed: {e}", job.id);
                std::thread::sleep(backoff::exponential_backoff(job.attempts));
                q.nack(job.id);
            }
        }
    }
}
