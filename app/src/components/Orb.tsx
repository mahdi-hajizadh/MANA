import type { OverlayState } from "../types";

interface OrbProps {
  state: OverlayState;
  size?: number;
}

export function Orb({ state, size = 56 }: OrbProps) {
  return (
    <div
      className={`mana-orb mana-orb--${state}`}
      style={{ width: size, height: size }}
      aria-hidden="true"
    >
      <span className="mana-orb__halo" />
      <span className="mana-orb__ring" />
      <span className="mana-orb__core" />
      <span className="mana-orb__shine" />
    </div>
  );
}
