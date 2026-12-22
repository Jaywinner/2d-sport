import React from 'react';
import {interpolate, spring, useCurrentFrame, useVideoConfig} from 'remotion';
import {tokensFor} from './style';

export type Shot = {
  start_sec: number;
  duration_sec: number;
  framing: string;
  text?: string;
};

export type Cue = {
  kind: string;
  text: string;
  at_sec: number;
};

// How long a cue stays on screen. Long enough to read, short enough that it does not
// sit there after the narrator has moved on.
const CUE_SECONDS = 2.8;

type Framing = {
  scale: [number, number];
  x: [number, number];
  y: [number, number];
};

// Every framing is a crop of the same illustration, so the picture changes without
// new artwork: the cut lands on the sentence boundary, the drift keeps it alive.
// Panel shots are the exception: they set the sentence beside the art instead of
// cropping into it, which costs no sharpness and reads as a deliberate edit.
export const isPanel = (framing: string): boolean => framing.startsWith('panel_');
const FRAMINGS: Record<string, Framing> = {
  wide: {scale: [1.0, 1.04], x: [0, 0], y: [0, -0.4]},
  panel_right: {scale: [1.0, 1.03], x: [0, 0], y: [0, 0]},
  panel_left: {scale: [1.0, 1.03], x: [0, 0], y: [0, 0]},
  push: {scale: [1.08, 1.16], x: [0, 0.7], y: [0, -0.7]},
  detail_a: {scale: [1.14, 1.2], x: [-4, -3], y: [-2, -1]},
  detail_b: {scale: [1.16, 1.2], x: [4, 3], y: [-1, 0]},
  top: {scale: [1.12, 1.18], x: [0, 0.4], y: [-5, -4]},
};

export const shotAt = (shots: Shot[] | undefined, seconds: number): {shot: Shot; progress: number} | null => {
  if (!shots || shots.length === 0) return null;
  let index = 0;
  for (let i = 0; i < shots.length; i += 1) {
    if (seconds >= shots[i].start_sec) index = i;
  }
  const shot = shots[index];
  const progress = Math.min(1, Math.max(0, (seconds - shot.start_sec) / Math.max(0.001, shot.duration_sec)));
  return {shot, progress};
};

// A crop cannot invent detail. `maxScale` is the widest crop the source image can
// take before it is being upscaled past its own resolution, so a 1280px illustration
// is never pushed to 2.5x just to make a cut.
export const framingTransform = (framing: string, progress: number, maxScale = 4): string => {
  const spec = FRAMINGS[framing] ?? FRAMINGS.wide;
  const limit = Math.max(1, maxScale);
  const scale = Math.min(limit, interpolate(progress, [0, 1], spec.scale));
  const x = interpolate(progress, [0, 1], spec.x);
  const y = interpolate(progress, [0, 1], spec.y);
  return `scale(${scale}) translate(${x}%, ${y}%)`;
};

const CUE_STYLE: Record<string, {label: string; size: number}> = {
  stat: {label: 'figure', size: 96},
  formation: {label: 'shape', size: 76},
  name: {label: 'name', size: 52},
  term: {label: 'term', size: 44},
};

export const CueCards: React.FC<{
  cues: Cue[] | undefined;
  seconds: number;
  style?: string;
}> = ({cues, seconds, style}) => {
  const tokens = tokensFor(style);
  const {fps} = useVideoConfig();
  if (!cues || cues.length === 0) return null;

  return (
    <>
      {cues.map((cue, index) => {
        const local = seconds - cue.at_sec;
        if (local < 0 || local > CUE_SECONDS) return null;
        const appear = spring({frame: local * fps, fps, config: {damping: 200}});
        const leave = interpolate(local, [CUE_SECONDS - 0.45, CUE_SECONDS], [1, 0], {
          extrapolateLeft: 'clamp',
          extrapolateRight: 'clamp',
        });
        const spec = CUE_STYLE[cue.kind] ?? CUE_STYLE.term;
        return (
          <div
            key={`${cue.kind}-${index}`}
            style={{
              position: 'absolute',
              right: 96,
              top: 120,
              opacity: appear * leave,
              transform: `translateY(${interpolate(appear, [0, 1], [24, 0])}px)`,
              backgroundColor: tokens.labelBackground,
              borderLeft: `10px solid ${tokens.accent}`,
              padding: '16px 26px',
              maxWidth: 620,
            }}
          >
            <div
              style={{
                fontFamily: tokens.fontFamily,
                fontSize: 18,
                letterSpacing: 4,
                textTransform: 'uppercase',
                color: tokens.accent,
                marginBottom: 6,
              }}
            >
              {spec.label}
            </div>
            <div
              style={{
                fontFamily: tokens.fontFamily,
                fontSize: spec.size,
                fontWeight: 700,
                lineHeight: 1,
                color: tokens.labelText,
                fontVariantNumeric: 'tabular-nums',
              }}
            >
              {cue.text}
            </div>
          </div>
        );
      })}
    </>
  );
};

// A passing pattern that draws itself while a tactical term is on screen. It is drawn
// over the artwork rather than into it, so a term needs no new illustration to get
// motion. Two legs and three nodes read as a move; parallel arrows read as decoration.
// Kept in the pitch band and clear of the title block, so the pattern never fights
// the type for the same corner of the frame.
const NODES = [
  {x: 720, y: 700},
  {x: 1080, y: 600},
  {x: 1430, y: 700},
];

export const TacticalMotion: React.FC<{
  active: boolean;
  seconds: number;
  accent: string;
}> = ({active, seconds, accent}) => {
  if (!active) return null;
  const leg = (delay: number) =>
    interpolate(seconds, [delay, delay + 0.55], [0, 1], {
      extrapolateLeft: 'clamp',
      extrapolateRight: 'clamp',
    });
  const legs = [
    {from: NODES[0], to: NODES[1], delay: 0.15},
    {from: NODES[1], to: NODES[2], delay: 0.75},
  ];
  return (
    <svg
      viewBox="0 0 1920 1080"
      style={{position: 'absolute', inset: 0, width: '100%', height: '100%', pointerEvents: 'none'}}
    >
      <defs>
        <marker
          id="fss-arrow"
          markerUnits="userSpaceOnUse"
          markerWidth="26"
          markerHeight="26"
          refX="18"
          refY="13"
          orient="auto"
        >
          <path d="M0,0 L26,13 L0,26 z" fill={accent} />
        </marker>
      </defs>
      {legs.map(({from, to, delay}, index) => (
        <line
          key={`${from.x}-${to.x}`}
          x1={from.x}
          y1={from.y}
          x2={to.x}
          y2={to.y}
          stroke={accent}
          strokeWidth={5}
          strokeLinecap="round"
          markerEnd="url(#fss-arrow)"
          opacity={0.7}
          pathLength={100}
          strokeDasharray={100}
          strokeDashoffset={interpolate(leg(delay), [0, 1], [100, 0])}
        />
      ))}
      {NODES.map((node, index) => (
        <circle
          key={`${node.x}-node`}
          cx={node.x}
          cy={node.y}
          r={11}
          fill={accent}
          opacity={interpolate(leg(index * 0.55), [0, 1], [0, 0.9], {
            extrapolateLeft: 'clamp',
            extrapolateRight: 'clamp',
          })}
        />
      ))}
    </svg>
  );
};
