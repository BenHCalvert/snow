// On-call SRE adversarial check (review packet whole-app, 46ea647): how long does the "Forecast snow (72 h)"
// ranking keep using a forecast.json whose status is "ok" but whose build is days old (scheduled job dead)?
import { describe, expect, it } from "vitest";
import fixture from "./test/fixtures/forecast.json";
import { next72, usable, type ForecastIndex } from "./forecast";

const idx = fixture as unknown as ForecastIndex;
const built = Date.parse(idx.built);

describe("stale ok forecast keeps ranking", () => {
  it("is still usable and ranks stations days after the build", () => {
    expect(usable(idx)).toBe(true); // status ok: no age check anywhere in usable()
    const site = Object.values(idx.sites!)[0];
    const lastHourWithRanking = [...Array(240).keys()].filter((h) => next72(site, built + h * 3_600_000) != null).pop()!;
    console.log(`ranking from a ${lastHourWithRanking} h old build is still shown (${(lastHourWithRanking / 24).toFixed(1)} days)`);
    // specs.md F29 (ASSUMED mechanics): the ranking blanks stations whose blend no longer covers 72 h. That holds,
    // but nothing marks the 1-4 day old ranking as old; Q5 (warning threshold) is UNDECIDED.
    expect(lastHourWithRanking).toBeGreaterThan(72);
  });
});
