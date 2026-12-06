/** Pure navigation lifecycle types shared across navigation core and UI without depending on browser adapters. */
export type NavigationKind = "device" | "simulation";

export type NavPhase =
  | "waiting"
  | "tracking"
  | "poor-accuracy"
  | "matching-hold"
  | "deviated"
  | "paused"
  | "arrived";

export type PauseReason =
  | "user"
  | "hidden"
  | "timer-gap"
  | "sim-limit"
  | "permission-denied"
  | "map-unavailable";
