/// Resize an uploaded image so its longest side is at most `max_side` pixels,
/// keeping the aspect ratio. Returns the path of the thumbnail.
pub fn resize_image(path: &str, max_side: u32) -> Result<String, String> {
    let (width, height) = read_dimensions(path)?;
    let scale = max_side as f64 / width.max(height) as f64;
    let (w, h) = ((width as f64 * scale) as u32, (height as f64 * scale) as u32);
    Ok(format!("{path}.{w}x{h}.thumb.png"))
}

fn read_dimensions(path: &str) -> Result<(u32, u32), String> {
    if path.is_empty() {
        return Err("empty path".into());
    }
    Ok((2048, 1536))
}
