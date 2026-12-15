import React from 'react';
import {Composition, type CalculateMetadataFunction} from 'remotion';
import {Episode, type EpisodeProps} from './Episode';

const defaultPalette = {
  navy: '#1F3446',
  yellow: '#E1A94B',
  cream: '#F6F3E9',
  teal: '#6FA9B8',
  charcoal: '#2B2B2B',
  white: '#FFFFFF',
};

export const defaultEpisodeProps: EpisodeProps = {
  episodeId: 'preview',
  title: 'Football Story Studio',
  brand: 'Football Story Studio',
  dryRun: true,
  fps: 30,
  width: 1920,
  height: 1080,
  palette: defaultPalette,
  scenes: [
    {
      sceneId: 'S01',
      title: 'Composition preview',
      imageUrl: '',
      durationInFrames: 90,
      animation: 'slow_push_in',
      camera: 'slow_push_in',
      onScreenText: 'PREVIEW',
      tacticalDiagram: {type: 'passing_lanes', labels: ['space', 'support']},
      narration: 'Preview scene used by the Remotion studio.',
    },
  ],
};

const calculateMetadata: CalculateMetadataFunction<EpisodeProps> = ({props}) => {
  const scenes = props.scenes ?? [];
  const durationInFrames = scenes.reduce(
    (sum, scene) => sum + Math.max(1, Math.round(scene.durationInFrames)),
    0,
  );
  return {
    durationInFrames: Math.max(1, durationInFrames),
    fps: props.fps || 30,
    width: props.width || 1920,
    height: props.height || 1080,
  };
};

export const RemotionRoot: React.FC = () => (
  <Composition
    id="Episode"
    component={Episode}
    durationInFrames={90}
    fps={30}
    width={1920}
    height={1080}
    defaultProps={defaultEpisodeProps}
    calculateMetadata={calculateMetadata}
  />
);
