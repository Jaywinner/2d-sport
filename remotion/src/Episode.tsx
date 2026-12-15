import React from 'react';
import {
  AbsoluteFill,
  Img,
  Series,
  interpolate,
  useCurrentFrame,
  useVideoConfig,
} from 'remotion';
import {Scene, type SceneProps} from './Scene';

export type EpisodeProps = {
  episodeId: string;
  title: string;
  brand: string;
  dryRun: boolean;
  fps: number;
  width: number;
  height: number;
  palette: {
    navy: string;
    yellow: string;
    cream: string;
    teal: string;
    charcoal: string;
    white: string;
  };
  scenes: SceneProps[];
};

export const Episode: React.FC<EpisodeProps> = ({title, brand, dryRun, palette, scenes}) => {
  const frame = useCurrentFrame();
  const {durationInFrames, fps} = useVideoConfig();
  const total = scenes.reduce((sum, scene) => sum + scene.durationInFrames, 0);
  const progress = Math.min(1, (frame + fps) / Math.max(1, durationInFrames));
  const showChrome = frame > fps * 1.2;

  return (
    <AbsoluteFill style={{backgroundColor: palette.navy}}>
      <Series>
        {scenes.map((scene, index) => (
          <Series.Sequence key={scene.sceneId} durationInFrames={scene.durationInFrames}>
            <Scene
              {...scene}
              palette={palette}
              index={index}
              total={scenes.length}
              brand={brand}
            />
          </Series.Sequence>
        ))}
      </Series>

      {/* Editorial chrome: a thin progress rule and the channel mark. */}
      <AbsoluteFill style={{pointerEvents: 'none'}}>
        <div
          style={{
            position: 'absolute',
            left: 0,
            bottom: 0,
            height: 8,
            width: `${progress * 100}%`,
            backgroundColor: palette.yellow,
            opacity: showChrome ? 0.9 : 0,
          }}
        />
        <div
          style={{
            position: 'absolute',
            right: 56,
            bottom: 34,
            display: 'flex',
            alignItems: 'center',
            gap: 14,
            opacity: showChrome ? 0.82 : 0,
            fontFamily: 'Helvetica, Arial, sans-serif',
            fontSize: 22,
            letterSpacing: 3,
            textTransform: 'uppercase',
            color: palette.cream,
          }}
        >
          <div style={{width: 10, height: 10, backgroundColor: palette.yellow}} />
          {brand}
        </div>
        <div
          style={{
            position: 'absolute',
            left: 56,
            bottom: 34,
            opacity: showChrome ? 0.72 : 0,
            fontFamily: 'Helvetica, Arial, sans-serif',
            fontSize: 20,
            letterSpacing: 2,
            color: palette.cream,
            maxWidth: '55%',
            overflow: 'hidden',
            whiteSpace: 'nowrap',
            textOverflow: 'ellipsis',
          }}
        >
          {title}
        </div>
        {dryRun ? (
          <div
            style={{
              position: 'absolute',
              right: 56,
              top: 44,
              padding: '10px 18px',
              backgroundColor: 'rgba(43,43,43,0.78)',
              border: `2px solid ${palette.yellow}`,
              color: palette.cream,
              fontFamily: 'Helvetica, Arial, sans-serif',
              fontSize: 18,
              letterSpacing: 2,
              textTransform: 'uppercase',
            }}
          >
            Development dry run
          </div>
        ) : null}
      </AbsoluteFill>
    </AbsoluteFill>
  );
};
