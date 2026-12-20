import React from 'react';
import {
  AbsoluteFill,
  Img,
  interpolate,
  spring,
  useCurrentFrame,
  useVideoConfig,
} from 'remotion';
import {TacticalOverlay} from './TacticalOverlay';
import {GRAIN_URL, tokensFor} from './style';
import {CueCards, TacticalMotion, framingTransform, shotAt, type Cue, type Shot} from './Cues';

export type SceneProps = {
  sceneId: string;
  title: string;
  imageUrl: string;
  durationInFrames: number;
  animation: string;
  camera: string;
  beats?: number;
  onScreenText?: string | null;
  tacticalDiagram?: {type: string; labels: string[]} | null;
  narration: string;
  style?: string;
  shots?: Shot[];
  cues?: Cue[];
};

type Palette = {
  navy: string;
  yellow: string;
  cream: string;
  teal: string;
  charcoal: string;
  white: string;
};

type SceneComponentProps = SceneProps & {
  palette: Palette;
  index: number;
  total: number;
  brand: string;
};

// A scene runs as long as its narration, and narration can be half a minute. One
// held frame for that long reads as a slideshow, so long scenes are cut into beats
// with a different framing each: the artwork stays, the shot changes.
const BEAT_FRAMINGS = [
  (p: number) => `scale(${interpolate(p, [0, 1], [1.0, 1.07])})`,
  (p: number) => `scale(${interpolate(p, [0, 1], [1.18, 1.26])}) translateX(${interpolate(p, [0, 1], [1.8, -1.8])}%)`,
  (p: number) => `scale(${interpolate(p, [0, 1], [1.24, 1.16])}) translateX(${interpolate(p, [0, 1], [-1.6, 1.6])}%)`,
  (p: number) => `scale(${interpolate(p, [0, 1], [1.12, 1.2])}) translateY(${interpolate(p, [0, 1], [-1.2, 1.2])}%)`,
];

const multiShotTransform = (progress: number, beats: number) => {
  const count = Math.max(1, Math.min(BEAT_FRAMINGS.length, beats));
  const scaled = progress * count;
  const beat = Math.min(count - 1, Math.floor(scaled));
  return BEAT_FRAMINGS[beat](scaled - beat);
};

const cameraTransform = (camera: string, progress: number, beats = 1) => {
  if (camera === 'multi_shot') return multiShotTransform(progress, beats);
  const eased = interpolate(progress, [0, 1], [0, 1]);
  switch (camera) {
    case 'slow_zoom_out':
      return `scale(${interpolate(eased, [0, 1], [1.1, 1.0])})`;
    case 'pan_left':
      return `scale(1.09) translateX(${interpolate(eased, [0, 1], [2.4, -2.4])}%)`;
    case 'pan_right':
      return `scale(1.09) translateX(${interpolate(eased, [0, 1], [-2.4, 2.4])}%)`;
    case 'static':
      return `scale(${interpolate(eased, [0, 1], [1.02, 1.035])})`;
    case 'slow_push_in':
    default:
      return `scale(${interpolate(eased, [0, 1], [1.0, 1.09])})`;
  }
};

export const Scene: React.FC<SceneComponentProps> = ({
  sceneId,
  title,
  imageUrl,
  durationInFrames,
  animation,
  camera,
  beats,
  onScreenText,
  tacticalDiagram,
  palette,
  index,
  total,
  brand,
  style,
  shots,
  cues,
}) => {
  const tokens = tokensFor(style);
  const frame = useCurrentFrame();
  const {fps} = useVideoConfig();
  const progress = Math.min(1, frame / Math.max(1, durationInFrames - 1));
  const seconds = frame / fps;

  // The narration decides the cut: each sentence gets its own framing, so the picture
  // changes when the voice moves on instead of holding one image for the whole scene.
  const current = shotAt(shots, seconds);
  const transform = current
    ? framingTransform(current.shot.framing, current.progress)
    : cameraTransform(camera, progress, beats);
  const termActive = Boolean(
    cues?.some((cue) => cue.kind === 'term' && seconds >= cue.at_sec && seconds <= cue.at_sec + 2.8)
  );

  const fadeFrames = Math.round(fps * 0.45);
  const fadeIn = interpolate(frame, [0, fadeFrames], [0, 1], {extrapolateRight: 'clamp'});
  const fadeOut = interpolate(frame, [durationInFrames - fadeFrames, durationInFrames], [1, 0], {
    extrapolateLeft: 'clamp',
  });
  const opacity = Math.min(fadeIn, fadeOut);

  const labelSpring = spring({frame: frame - Math.round(fps * 0.35), fps, config: {damping: 200}});
  const labelY = interpolate(labelSpring, [0, 1], [36, 0]);
  const titleSpring = spring({frame: frame - Math.round(fps * 0.55), fps, config: {damping: 200}});

  const showLabel = Boolean(onScreenText);
  const isDiagramScene = Boolean(tacticalDiagram) || animation === 'tactical_arrows';

  return (
    <AbsoluteFill style={{backgroundColor: tokens.background, opacity}}>
      <AbsoluteFill style={{overflow: 'hidden'}}>
        <Img
          src={imageUrl}
          style={{
            width: '100%',
            height: '100%',
            objectFit: 'cover',
            filter: tokens.imageFilter,
            transform,
          }}
        />
      </AbsoluteFill>

      {/* Soft editorial scrims keep type legible without hiding the artwork. */}
      <AbsoluteFill style={{background: tokens.scrim}} />

      {tokens.vignette ? <AbsoluteFill style={{background: tokens.vignette}} /> : null}
      {tokens.grainOpacity > 0 ? (
        <AbsoluteFill
          style={{backgroundImage: GRAIN_URL, opacity: tokens.grainOpacity, mixBlendMode: 'multiply'}}
        />
      ) : null}

      {showLabel ? (
        <div
          style={{
            position: 'absolute',
            left: 96,
            top: 96,
            transform: `translateY(${labelY}px)`,
            opacity: labelSpring,
            display: 'flex',
            alignItems: 'stretch',
            gap: 0,
            maxWidth: '70%',
          }}
        >
          <div style={{width: 12, backgroundColor: tokens.accent}} />
          <div
            style={{
              backgroundColor: tokens.labelBackground,
              padding: '18px 28px',
              fontFamily: tokens.fontFamily,
              fontSize: 40,
              fontWeight: 700,
              letterSpacing: tokens.labelSpacing,
              textTransform: tokens.labelTransform,
              color: tokens.labelText,
            }}
          >
            {onScreenText}
          </div>
        </div>
      ) : null}

      <TacticalMotion active={termActive} seconds={seconds} accent={tokens.accent} />
      <CueCards cues={cues} seconds={seconds} style={style} />

      {isDiagramScene ? (
        <TacticalOverlay
          palette={palette}
          startFrame={Math.round(fps * 0.6)}
          labels={tacticalDiagram?.labels ?? ['space', 'support', 'switch']}
          mode={animation === 'formation_build' ? 'formation' : 'arrows'}
        />
      ) : null}

      <div
        style={{
          position: 'absolute',
          left: 96,
          bottom: 104,
          opacity: titleSpring,
          transform: `translateY(${interpolate(titleSpring, [0, 1], [28, 0])}px)`,
          maxWidth: '72%',
        }}
      >
        <div
          style={{
            width: 84,
            height: 8,
            backgroundColor: tokens.accent,
            marginBottom: 20,
            transform: `scaleX(${titleSpring})`,
            transformOrigin: 'left',
          }}
        />
        <div
          style={{
            fontFamily: tokens.fontFamily,
            fontSize: 54,
            fontWeight: tokens.titleWeight,
            lineHeight: 1.12,
            color: tokens.text,
            letterSpacing: -0.5,
            textShadow: tokens.vignette ? 'none' : '0 2px 18px rgba(0,0,0,0.35)',
          }}
        >
          {title}
        </div>
        <div
          style={{
            marginTop: 16,
            fontFamily: tokens.fontFamily,
            fontSize: 22,
            letterSpacing: 3,
            textTransform: 'uppercase',
            color: tokens.accent,
          }}
        >
          {brand} · scene {index + 1}/{total}
        </div>
      </div>

    </AbsoluteFill>
  );
};
