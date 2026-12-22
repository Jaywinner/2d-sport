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
import {
  CueCards,
  TacticalMotion,
  framingTransform,
  isPanel,
  shotAt,
  type Cue,
  type Shot,
} from './Cues';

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
  imageWidth?: number;
  imageHeight?: number;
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
  imageWidth,
}) => {
  const tokens = tokensFor(style);
  const frame = useCurrentFrame();
  const {fps} = useVideoConfig();
  const progress = Math.min(1, frame / Math.max(1, durationInFrames - 1));
  const seconds = frame / fps;

  // The narration decides the cut: each sentence gets its own framing, so the picture
  // changes when the voice moves on instead of holding one image for the whole scene.
  // A crop is an upscale. 1280px artwork in a 1920px frame is already stretched 1.5x,
  // so a shot may only add a little on top of that before it reads as mush.
  const maxScale = imageWidth ? Math.min(4, Math.max(1, (1.8 * imageWidth) / 1920)) : 4;
  const current = shotAt(shots, seconds);
  const transform = current
    ? framingTransform(current.shot.framing, current.progress, maxScale)
    : cameraTransform(camera, progress, beats);

  // A hard cut between two crops of one drawing reads as a jolt. Each cut dips through
  // the page colour for a fifth of a second, which reads as an edit rather than a jump.
  const cutDip = (shots ?? []).reduce((worst, shot) => {
    const distance = Math.abs(seconds - shot.start_sec);
    if (shot.start_sec <= 0) return worst;
    const dip = distance < 0.18 ? 1 - distance / 0.18 : 0;
    return Math.max(worst, dip);
  }, 0);
  const panelSide = current && isPanel(current.shot.framing)
    ? current.shot.framing === 'panel_right'
      ? 'right'
      : 'left'
    : null;
  const panelQuote = (() => {
    const raw = (current?.shot.text ?? '').replace(/\s+/g, ' ').trim();
    if (raw.length <= 110) return raw;
    const cut = raw.slice(0, 110);
    const stop = cut.lastIndexOf(' ');
    return `${cut.slice(0, stop > 60 ? stop : 110)}…`;
  })();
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
        {panelSide ? (
          <div
            style={{
              display: 'flex',
              flexDirection: panelSide === 'right' ? 'row' : 'row-reverse',
              width: '100%',
              height: '100%',
            }}
          >
            <div style={{width: '62%', height: '100%', overflow: 'hidden', minWidth: 0}}>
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
            </div>
            <div
              style={{
                width: '38%',
                height: '100%',
                boxSizing: 'border-box',
                minWidth: 0,
                backgroundColor: tokens.background,
                display: 'flex',
                flexDirection: 'column',
                justifyContent: 'center',
                padding: '0 56px',
                gap: 26,
              }}
            >
              <div style={{width: 72, height: 8, backgroundColor: tokens.accent}} />
              <div
                style={{
                  fontFamily: tokens.fontFamily,
                  fontSize: 40,
                  lineHeight: 1.35,
                  color: tokens.text,
                  fontWeight: 400,
                }}
              >
                {panelQuote}
              </div>
            </div>
          </div>
        ) : (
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
        )}
      </AbsoluteFill>

      {cutDip > 0 ? (
        <AbsoluteFill style={{backgroundColor: tokens.background, opacity: cutDip * 0.85}} />
      ) : null}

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

      <TacticalMotion
        active={termActive && !panelSide}
        seconds={seconds}
        accent={tokens.accent}
      />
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
      </div>

    </AbsoluteFill>
  );
};
