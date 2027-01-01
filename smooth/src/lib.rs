//! EZS-Core (github.com/mhassan999/EZS-Core, by mhassan999) for a window that must never wait: pictures go in, and a
//! thread makes the one that belongs between the last two. The window asks whether it is there yet.

use ezs_core::{Core, Detail, Stream};
use std::collections::VecDeque;
use std::panic::{catch_unwind, AssertUnwindSafe};
use std::sync::{Arc, Condvar, Mutex};
use std::thread::JoinHandle;

/// What `smooth_take` answers.
const NOT_YET: i32 = 0;
const MADE: i32 = 1;
/// The two pictures show different things, so nothing goes between them.
const HOLD: i32 = 2;
/// There were no two pictures to go between.
const NONE: i32 = 3;
const BROKEN: i32 = -1;

struct Job {
    px: Vec<u8>,
    w: u32,
    h: u32,
    number: u64,
    /// Nothing before this one counts.
    fresh: bool,
}

/// What came of one picture: its number, the answer, and the one made before it.
struct Done(u64, i32, Vec<u8>);

/// Pictures that may wait, and answers that nobody fetched.
const QUEUE: usize = 2;

#[derive(Default)]
struct Desk {
    jobs: VecDeque<Job>,
    done: VecDeque<Done>,
    /// Empty pictures to use again.
    spare: Vec<Vec<u8>>,
    pushed: u64,
    /// The last one had to be passed over, so the next has no neighbour.
    missed: bool,
    ms: f32,
    why: String,
    over: bool,
}

/// The model sees half the picture: as good on a screen, and a picture is there in time. Where that is too slow, a quarter.
fn detail(w: u32, h: u32, slow: bool) -> Detail {
    if slow { Detail::Quarter } else if w * h > 600_000 { Detail::Half } else { Detail::Full }
}

struct Smooth {
    desk: Arc<(Mutex<Desk>, Condvar)>,
    worker: Option<JoinHandle<()>>,
}

fn work(desk: &(Mutex<Desk>, Condvar)) -> Result<(), String> {
    let core = Core::new(None).map_err(|e| e.to_string())?;
    let mut stream: Option<Stream> = None;
    let (mut slow, mut late, mut last) = (false, 0, std::time::Instant::now());
    loop {
        let job = {
            let mut d = desk.0.lock().unwrap();
            loop {
                if d.over {
                    return Ok(());
                }
                if let Some(j) = d.jobs.pop_front() {
                    break j;
                }
                d = desk.1.wait(d).unwrap();
            }
        };
        // A new one takes longer than a beat, so only another size gets one.
        if stream.as_ref().is_none_or(|s| s.size() != (job.w, job.h)) {
            stream = Some(Stream::new(&core, job.w, job.h, detail(job.w, job.h, slow)).map_err(|e| e.to_string())?);
        }
        let s = stream.as_mut().unwrap();
        if job.fresh {
            s.reset();
        }
        let start = std::time::Instant::now();
        let (answer, made) = match s.push_bgra(&job.px).map_err(|e| e.to_string())? {
            None => (NONE, Vec::new()),
            Some(p) if p.show => (MADE, s.read_made().map_err(|e| e.to_string())?),
            Some(_) => (HOLD, Vec::new()),
        };
        let took = start.elapsed();
        // One that is still at work when the next comes, again and again, is too slow for this card.
        late = if took.as_secs_f32() > 0.8 * last.elapsed().as_secs_f32().max(0.001) && took.as_millis() > 8 { late + 1 } else { 0 };
        last = std::time::Instant::now();
        if late > 20 && !slow {
            (slow, stream) = (true, None);
        }
        let mut d = desk.0.lock().unwrap();
        d.ms = took.as_secs_f32() * 1000.0;
        d.done.push_back(Done(job.number, answer, made));
        d.spare.push(job.px);
        while d.done.len() > 4 {
            let old = d.done.pop_front().unwrap().2;
            d.spare.push(old);
        }
        d.spare.truncate(4);
    }
}

/// Starts it. The shaders and the model take a moment; until then `smooth_take` answers 0.
#[no_mangle]
pub extern "C" fn smooth_open() -> u64 {
    let desk = Arc::new((Mutex::new(Desk::default()), Condvar::new()));
    let theirs = desk.clone();
    let worker = std::thread::Builder::new().name("smooth".into()).spawn(move || {
        let end = catch_unwind(AssertUnwindSafe(|| work(&theirs))).unwrap_or_else(|_| Err("it stopped by itself".into()));
        if let Err(why) = end {
            let mut d = theirs.0.lock().unwrap_or_else(|p| p.into_inner());
            (d.why, d.over) = (why, true);
        }
    });
    match worker {
        Ok(w) => Box::into_raw(Box::new(Smooth { desk, worker: Some(w) })) as u64,
        Err(_) => 0,
    }
}

/// # Safety
/// `at` comes from `smooth_open` and was not closed.
unsafe fn known<'a>(at: u64) -> Option<&'a Smooth> {
    (at as *const Smooth).as_ref()
}

/// The next picture: `w` by `h`, blue, green, red and one more byte. It is copied. `fresh` forgets what came before. The
/// answer is its number, to ask for what came of it.
///
/// # Safety
/// `px` has `long` bytes, and `at` comes from `smooth_open`.
#[no_mangle]
pub unsafe extern "C" fn smooth_push(at: u64, px: *const u8, long: u64, w: u32, h: u32, fresh: i32) -> i64 {
    let Some(s) = known(at) else { return BROKEN as i64 };
    if px.is_null() || long != w as u64 * h as u64 * 4 || w < 64 || h < 64 {
        return BROKEN as i64;
    }
    let mut d = s.desk.0.lock().unwrap_or_else(|p| p.into_inner());
    if d.over {
        return BROKEN as i64;
    }
    d.pushed += 1;
    let number = d.pushed;
    if d.jobs.len() >= QUEUE {
        d.missed = true;
        d.done.push_back(Done(number, NONE, Vec::new()));
        return number as i64;
    }
    let mut copy = d.spare.pop().unwrap_or_default();
    copy.clear();
    copy.extend_from_slice(std::slice::from_raw_parts(px, long as usize));
    let fresh = fresh != 0 || std::mem::take(&mut d.missed);
    d.jobs.push_back(Job { px: copy, w, h, number, fresh });
    s.desk.1.notify_one();
    number as i64
}

/// Whether the picture before the one with this `number` is there: 0 not yet, 1 it is now in `to`, 2 nothing goes there, as the
/// two do not belong together, 3 there was nothing before it, -1 it is broken. `ms` is how long it took.
///
/// # Safety
/// `to` has room for `long` bytes, `ms` for one number, and `at` comes from `smooth_open`.
#[no_mangle]
pub unsafe extern "C" fn smooth_take(at: u64, number: u64, to: *mut u8, long: u64, ms: *mut f32) -> i32 {
    let Some(s) = known(at) else { return BROKEN };
    let mut d = s.desk.0.lock().unwrap_or_else(|p| p.into_inner());
    if d.over {
        return BROKEN;
    }
    let Some(i) = d.done.iter().position(|x| x.0 == number) else { return if d.done.iter().any(|x| x.0 > number) { NONE } else { NOT_YET } };
    let Done(_, answer, made) = d.done.remove(i).unwrap();
    if !ms.is_null() {
        *ms = d.ms;
    }
    if answer == MADE {
        if to.is_null() || made.len() as u64 != long {
            return NONE;
        }
        std::ptr::copy_nonoverlapping(made.as_ptr(), to, made.len());
        d.spare.push(made);
    }
    answer
}

/// Why it broke, in UTF-8. The answer is how many bytes that is.
///
/// # Safety
/// `to` has room for `long` bytes, and `at` comes from `smooth_open`.
#[no_mangle]
pub unsafe extern "C" fn smooth_why(at: u64, to: *mut u8, long: u64) -> u64 {
    let Some(s) = known(at) else { return 0 };
    let d = s.desk.0.lock().unwrap_or_else(|p| p.into_inner());
    let n = d.why.len().min(long as usize);
    if !to.is_null() {
        std::ptr::copy_nonoverlapping(d.why.as_ptr(), to, n);
    }
    n as u64
}

/// Ends it, and waits until its thread is gone.
///
/// # Safety
/// `at` comes from `smooth_open`, and is not used again.
#[no_mangle]
pub unsafe extern "C" fn smooth_close(at: u64) {
    if at == 0 {
        return;
    }
    let mut s = Box::from_raw(at as *mut Smooth);
    s.desk.0.lock().unwrap_or_else(|p| p.into_inner()).over = true;
    s.desk.1.notify_all();
    if let Some(w) = s.worker.take() {
        let _ = w.join();
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const W: u32 = 640;
    const H: u32 = 360;

    /// A textured square on a textured ground, `x` pixels in.
    fn picture(x: i32) -> Vec<u8> {
        let mut v = Vec::with_capacity((W * H * 4) as usize);
        for j in 0..H as i32 {
            for i in 0..W as i32 {
                let inside = (x..x + 120).contains(&i) && (120..240).contains(&j);
                // Uneven, so that no shift looks like another.
                let speck = |a: i32, b: i32| (a * 7919 + b * 104729 + a * b * 31).rem_euclid(97);
                let c = if inside { 150 + speck((i - x) / 10, j / 10) } else { 20 + speck(i / 24, j / 24) / 2 };
                v.extend([c as u8, c as u8, c as u8, 255]);
            }
        }
        v
    }

    fn wait(at: u64, number: i64, to: &mut [u8]) -> i32 {
        let mut ms = 0f32;
        for _ in 0..6000 {
            let a = unsafe { smooth_take(at, number as u64, to.as_mut_ptr(), to.len() as u64, &mut ms) };
            if a != NOT_YET {
                return a;
            }
            std::thread::sleep(std::time::Duration::from_millis(5));
        }
        panic!("it never answered");
    }

    #[test]
    fn what_moved_is_halfway() {
        let at = smooth_open();
        let mut to = vec![0u8; (W * H * 4) as usize];
        for (x, want) in [(200, NONE), (216, MADE), (232, MADE)] {
            let p = picture(x);
            let n = unsafe { smooth_push(at, p.as_ptr(), p.len() as u64, W, H, 0) };
            assert_eq!(wait(at, n, &mut to), want);
        }
        let off = |x: i32| -> f64 { picture(x).iter().zip(&to).map(|(a, b)| a.abs_diff(*b) as f64).sum::<f64>() / to.len() as f64 };
        assert!(off(224) < off(216) / 3.0 && off(224) < off(232) / 3.0, "{} {} {}", off(216), off(224), off(232));
        unsafe { smooth_close(at) };
    }

    /// Pictures that come faster than it can begin must not keep it from ever ending one.
    #[test]
    fn a_steady_run_gets_made_ones() {
        let at = smooth_open();
        let mut to = vec![0u8; (W * H * 4) as usize];
        let mut made = 0;
        for i in 0..150 {
            let p = picture(100 + i * 2);
            let n = unsafe { smooth_push(at, p.as_ptr(), p.len() as u64, W, H, 0) };
            std::thread::sleep(std::time::Duration::from_millis(33));
            let mut ms = 0f32;
            made += (unsafe { smooth_take(at, n as u64, to.as_mut_ptr(), to.len() as u64, &mut ms) } == MADE) as i32;
        }
        assert!(made > 75, "{made} of 150");
        unsafe { smooth_close(at) };
    }

    #[test]
    fn nothing_goes_before_the_first_and_wrong_sizes_are_refused() {
        let at = smooth_open();
        let p = picture(10);
        assert_eq!(unsafe { smooth_push(at, p.as_ptr(), 7, W, H, 0) }, BROKEN as i64);
        let n = unsafe { smooth_push(at, p.as_ptr(), p.len() as u64, W, H, 1) };
        assert_eq!(wait(at, n, &mut vec![0u8; p.len()]), NONE);
        unsafe { smooth_close(at) };
        unsafe { smooth_close(0) };
    }
}
