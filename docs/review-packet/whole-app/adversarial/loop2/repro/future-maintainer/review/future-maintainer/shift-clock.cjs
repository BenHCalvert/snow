// Preload for `node --require`: shifts the wall clock by SHIFT_DAYS (can be negative), so a test suite can be run
// "on another day". Fake timers in tests still work (they replace Date themselves).
const shift = Number(process.env.SHIFT_DAYS || 0) * 86_400_000;
const RealDate = Date;
class ShiftedDate extends RealDate {
  constructor(...a) { if (a.length === 0) super(RealDate.now() + shift); else super(...a); }
  static now() { return RealDate.now() + shift; }
}
globalThis.Date = ShiftedDate;
