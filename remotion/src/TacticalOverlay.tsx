import React from 'react';
import {interpolate, spring, useCurrentFrame, useVideoConfig} from 'remotion';

type Palette = {
  navy: string;
  yellow: string;
  cream: string;
  teal: string;
  charcoal: string;
  white: string;
};

type Props = {
  palette: Palette;
  labels: string[];
  startFrame: number;
  mode: 'arrows' | 'formation';
};

const LANES = [
  {x1: 300, y1: 720, x2: 780, y2: 520},
  {x1: 780, y1: 520, x2: 1240, y2: 640},
  {x1: 1240, y1: 640, x2: 1620, y2: 430},
];

const NODES = [
  {cx: 300, cy: 720},
  {cx: 640, cy: 620},
  {cx: 980, cy: 700},
  {cx: 1300, cy: 560},
  {cx: 1620, cy: 430},
];

export const TacticalOverlay: React.FC<Props> = ({palette, labels, startFrame, mode}) => {
  const frame = useCurrentFrame();
  const {fps} = useVideoConfig();
  const local = frame - startFrame;
  if (local < 0) return null;

  return (
    <svg
      viewBox="0 0 1920 1080"
      style={{position: 'absolute', inset: 0, width: '100%', height: '100%', pointerEvents: 'none'}}
    >
      <defs>
        <marker
          id="fss-arrowhead"
          markerWidth="4"
          markerHeight="4"
          refX="2"
          refY="2"
          orient="auto"
          markerUnits="strokeWidth"
        >
          <path d="M0,0 L4,2 L0,4 Z" fill={palette.yellow} />
        </marker>
      </defs>

      {mode === 'arrows'
        ? LANES.map((lane, index) => {
            const delay = Math.round(fps * 0.28 * index);
            const draw = interpolate(local - delay, [0, Math.round(fps * 0.7)], [0, 1], {
              extrapolateLeft: 'clamp',
              extrapolateRight: 'clamp',
            });
            const length = 620;
            return (
              <line
                key={`lane-${index}`}
                x1={lane.x1}
                y1={lane.y1}
                x2={lane.x2}
                y2={lane.y2}
                stroke={palette.yellow}
                strokeWidth={9}
                strokeLinecap="round"
                strokeDasharray={length}
                strokeDashoffset={length * (1 - draw)}
                markerEnd="url(#fss-arrowhead)"
                opacity={0.92}
              />
            );
          })
        : null}

      {NODES.map((node, index) => {
        const pop = spring({
          frame: local - Math.round(fps * 0.15 * index),
          fps,
          config: {damping: 14, mass: 0.6},
        });
        return (
          <g key={`node-${index}`} opacity={pop}>
            <circle
              cx={node.cx}
              cy={node.cy}
              r={26 * pop}
              fill={palette.cream}
              stroke={palette.navy}
              strokeWidth={5}
            />
            <circle cx={node.cx} cy={node.cy} r={9 * pop} fill={palette.navy} />
          </g>
        );
      })}

      {labels.slice(0, 4).map((label, index) => {
        const appear = spring({
          frame: local - Math.round(fps * 0.5) - Math.round(fps * 0.22 * index),
          fps,
          config: {damping: 200},
        });
        const node = NODES[(index + 1) % NODES.length];
        return (
          <g key={`label-${label}`} opacity={appear}>
            <rect
              x={node.cx - 16}
              y={node.cy - 112}
              width={Math.max(150, label.length * 16 + 48)}
              height={58}
              rx={4}
              fill="rgba(31,52,70,0.94)"
              stroke={palette.yellow}
              strokeWidth={3}
            />
            <text
              x={node.cx + 8}
              y={node.cy - 72}
              fill={palette.cream}
              fontFamily="Helvetica, Arial, sans-serif"
              fontSize={25}
              fontWeight={700}
              letterSpacing={2}
            >
              {label.toUpperCase()}
            </text>
          </g>
        );
      })}
    </svg>
  );
};
