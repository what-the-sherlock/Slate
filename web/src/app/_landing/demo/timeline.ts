/**
 * The landing hero's product story (docs/UI_DESIGN.md §4.0), told on one clock (lib/motion
 * useClock): logos fly in and sources sync → ask with @ → Slate thinks → a cited answer streams in → hover
 * and open a citation → a source you can't open is skipped. Every moment is in milliseconds from
 * the start of the loop. `ms === -1` means reduced motion: render the finished frame.
 */
export const TICK = 50;
export const TOTAL = 25_000;

export const QUESTION_A = "What changed in our refund policy ";
export const QUESTION_B = " and was support told?";

export const T = {
  // 1 · Connect: an onboarding card. The pointer connects Drive, the rest connect in a cascade,
  // Continue folds the card into the sidebar's Sources list, and the rows sync.
  cardIn: 0,
  driveClick: 900,
  driveDone: 1_300,
  connectEvery: 220,
  spinFor: 350,
  continueReady: 2_350,
  continueClick: 2_650,
  foldStart: 2_800,
  rowsIn: 2_850,
  foldEnd: 3_350,
  rowEvery: 90,
  syncFor: 650,
  welcomeIn: 3_700,
  // 2 · Ask
  composerFocus: 3_900,
  typeA: 4_100,
  perChar: 38,
  atSign: 5_450,
  menuOpen: 5_550,
  menuPick: 6_250,
  chipIn: 6_400,
  typeB: 6_550,
  sendReady: 7_400,
  send: 7_800,
  // 3 · Think
  thinkStart: 8_000,
  stepEvery: 620,
  thoughtDone: 10_700,
  // 4 · Answer
  sourcesIn: 10_800,
  streamStart: 11_050,
  perToken: 85,
  chipsIn: 14_300,
  // 5 · Verify
  cardOpen: 15_500,
  panelOpen: 17_000,
  // 6 · Stay private
  lockedRow: 19_300,
  toastIn: 20_000,
  toastOut: 23_400,
  // 7 · Reset
  fadeOut: 24_300,
} as const;

/** Has the story reached `start`? Always true in the finished (reduced-motion) frame. */
export function reached(ms: number, start: number): boolean {
  return ms < 0 || ms >= start;
}

/** Between `start` (inclusive) and `end` (exclusive). Never true in the finished frame. */
export function between(ms: number, start: number, end: number): boolean {
  return ms >= start && ms < end;
}

/** The chapters named under the frame; clicking one seeks the clock to its start. */
export const BEATS = [
  { label: "Connect", start: 0 },
  { label: "Ask", start: T.composerFocus - 300 },
  { label: "Get a cited answer", start: T.thinkStart },
  { label: "Verify", start: T.chipsIn },
  { label: "Stay private", start: T.lockedRow - 300 },
] as const;

/** Index of the chapter playing at `ms` (the last one in the finished frame). */
export function beatOf(ms: number): number {
  if (ms < 0) return BEATS.length - 1;
  let i = 0;
  BEATS.forEach((b, j) => {
    if (ms >= b.start) i = j;
  });
  return i;
}

/** Where the pretend pointer is headed, and when it presses. Targets are data-demo-target ids. */
export type PointerKey = { at: number; target: string | null; press?: boolean };

export const POINTER: readonly PointerKey[] = [
  { at: 0, target: null },
  { at: 350, target: "rest" },
  { at: 550, target: "tile-drive" },
  { at: 900, target: "tile-drive", press: true },
  { at: 1_050, target: "tile-drive" },
  { at: 2_350, target: "continue" },
  { at: 2_650, target: "continue", press: true },
  { at: 2_800, target: "continue" },
  { at: 3_300, target: "rest" },
  { at: 3_500, target: "composer" },
  { at: 3_850, target: "composer", press: true },
  { at: 4_050, target: "composer" },
  { at: 5_650, target: "menu-drive" },
  { at: 6_150, target: "menu-drive", press: true },
  { at: 6_350, target: "rest-low" },
  { at: 7_400, target: "send" },
  { at: 7_700, target: "send", press: true },
  { at: 7_900, target: "rest-low" },
  { at: 8_300, target: null },
  { at: 14_500, target: "rest" },
  { at: 14_700, target: "cite-2" },
  { at: 16_600, target: "cite-2", press: true },
  { at: 16_800, target: "cite-2" },
  { at: 17_600, target: "rest-low" },
  { at: 18_200, target: null },
];

/** The pointer key in force at `ms` (none in the finished frame). */
export function pointerAt(ms: number): PointerKey {
  if (ms < 0) return { at: -1, target: null };
  let key: PointerKey = POINTER[0]!;
  for (const k of POINTER) if (ms >= k.at) key = k;
  return key;
}

/** How many of `count` things have appeared, one every `every` ms from `start`. */
export function shownCount(ms: number, start: number, every: number, count: number): number {
  if (ms < 0) return count;
  return Math.max(0, Math.min(count, Math.floor((ms - start) / every) + 1));
}

export type TileState = "idle" | "hover" | "connecting" | "connected";

/** Onboarding tile `i` (0 = Google Drive, which the pointer clicks; the rest cascade after it). */
export function tileState(ms: number, i: number): TileState {
  if (ms < 0) return "connected";
  if (i === 0) {
    if (ms < T.driveClick - 250) return ms >= 700 ? "hover" : "idle";
    if (ms < T.driveClick) return "hover";
    return ms < T.driveDone ? "connecting" : "connected";
  }
  const start = T.driveDone + (i - 1) * T.connectEvery;
  if (ms < start) return "idle";
  return ms < start + T.spinFor ? "connecting" : "connected";
}

/** When sidebar row `i` appears, after the card folds into the list. */
export function rowAt(i: number): number {
  return T.rowsIn + i * T.rowEvery;
}
