// Smart idle/silence watcher for the A3MELY Live Study Room.
// After `warnMs` of inactivity, asks the tutor to gently check if the student is still there.
// After `endMs` of inactivity, gracefully ends the meeting to save quota and battery.

export class StudyIdleGuard {
  constructor({ warnMs = 90_000, endMs = 180_000, onWarn, onTimeout }) {
    this.warnMs = warnMs;
    this.endMs = endMs;
    this.onWarn = onWarn;
    this.onTimeout = onTimeout;

    this.lastActivity = Date.now();
    this.warned = false;
    this.timer = null;
  }

  start() {
    this.stop();
    this.lastActivity = Date.now();
    this.warned = false;
    this.timer = setInterval(() => this._tick(), 3000);
  }

  touch() {
    this.lastActivity = Date.now();
    this.warned = false;
  }

  _tick() {
    const idle = Date.now() - this.lastActivity;
    if (!this.warned && idle >= this.warnMs) {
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
