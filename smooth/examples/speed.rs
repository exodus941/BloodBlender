//! How long a made picture takes: speed WIDE HIGH [PAUSE_MS]. Each detail, without this program's own drawing beside it.

use ezs_core::{Core, Detail, Stream};
use std::time::{Duration, Instant};

fn main() {
    let a: Vec<u64> = std::env::args().skip(1).filter_map(|x| x.parse().ok()).collect();
    let (w, h, pause) = (a[0] as u32, a[1] as u32, a.get(2).copied().unwrap_or(0));
    let core = Core::new(None).expect("no card");
    let picture = |t: u32| -> Vec<u8> {
        (0..h).flat_map(|y| (0..w).flat_map(move |x| { let v = (((x + t * 6) / 23 * 7919 + y / 19 * 104729) % 251) as u8; [v, v / 2, 255 - v, 255] })).collect()
    };
    let pictures: Vec<Vec<u8>> = (0..8).map(picture).collect();
    for (name, d) in [("Full", Detail::Full), ("Half", Detail::Half), ("Quarter", Detail::Quarter), ("Eighth", Detail::Eighth)] {
        let Ok(mut s) = Stream::new(&core, w, h, d) else { println!("{name}: no"); continue };
        let (mut push, mut gpu, mut read, mut n) = (0.0, 0.0, 0.0, 0.0);
        for i in 0..48 {
            std::thread::sleep(Duration::from_millis(pause));
            let t = Instant::now();
            let p = s.push_bgra(&pictures[i % 8]).unwrap();
            let t1 = t.elapsed().as_secs_f64() * 1000.0;
            let _ = s.read_made().unwrap();
            let t2 = t.elapsed().as_secs_f64() * 1000.0;
            if let (Some(p), true) = (p, i > 8) { push += t1; read += t2 - t1; gpu += p.gpu_ms; n += 1.0 }
        }
        println!("{name}: in all {:.1} ms (push {:.1}, of that on the card {:.1}; back {:.1})", (push + read) / n, push / n, gpu / n, read / n);
    }
}
