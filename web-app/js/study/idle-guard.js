// Smart 3-stage idle/silence watcher for the A3MELY Live Study Room.
// - Stage 1 (`nudgeMs`): tutor proactively checks in so the call never feels awkwardly silent.
// - Stage 2 (`warnMs`) : gentle final warning before auto-closing the call.
// - Stage 3 (`endMs`)  : gracefully ends the meeting so it never stays open forever.

export class StudyIdleGuard {
  constructor({
    nudgeMs = 25_000,
    warnMs = 65_000,
    endMs = 110_000,
    onNudge,
    onWarn,
    onTimeout,
  }) {
    this.nudgeMs = nudgeMs;
    this.warnMs = warnMs;
    this.endMs = endMs;
    this.onNudge = onNudge;
    this.onWarn = onWarn;
    this.onTimeout = onTimeout;

    this.lastActivity = Date.now();
    this.nudged = false;
    this.warned = false;
    this.timer = null;
  }

  start() {
    this.stop();
    this.lastActivity = Date.now();
    this.nudged = false;
    this.warned = false;
    this.timer = setInterval(() => this._tick(), 2500);
  }

  touch() {
    this.lastActivity = Date.now();
    this.nudged = false;
    this.warned = false;
  }

  _tick() {
    const idle = Date.now() - this.lastActivity;
    if (!this.nudged && idle >= this.nudgeMs) {
      this.nudged = true;
      this.onNudge?.();
    } else if (!this.warned && idle >= this.warnMs) {
      this.warned = true;
      this.onWarn?.();
    } else if (idle >= this.endMs) {
      this.stop();
      this.onTimeout?.();
    }
  }

  stop() {
    if (this.timer) {
      clearInterval(this.timer);
      this.timer = null;
    }
  }
}
