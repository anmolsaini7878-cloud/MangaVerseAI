// One active playback session at a time, across every narrator instance
// (Story Mode, the tutorial, previews; browser voices and Mithi).
//
// Browsers have ONE global speechSynthesis queue: a second narrator calling
// cancel() kills the first one's utterance, which then reports an error it did
// not cause. Claiming playback first stops the previous owner through its own
// stop(), so it ends cleanly ("stopped", no false error) and nothing overlaps.

export interface PlaybackOwner {
  stop(): void;
}

let current: PlaybackOwner | null = null;

/** Make `owner` the only active narrator; the previous one is stopped. */
export function claimPlayback(owner: PlaybackOwner): void {
  if (current === owner) return;
  const previous = current;
  current = owner;
  if (previous) {
    try {
      previous.stop();
    } catch {
      /* a failing stop must not block the new session */
    }
  }
}

/** Forget `owner` if it is still the active one (after it stops). */
export function releasePlayback(owner: PlaybackOwner): void {
  if (current === owner) current = null;
}

export function activePlaybackOwner(): PlaybackOwner | null {
  return current;
}
