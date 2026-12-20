import type {CSSProperties} from 'react';

export type StyleName = 'editorial' | 'ink';

export type StyleTokens = {
  background: string;
  accent: string;
  text: string;
  labelBackground: string;
  labelText: string;
  fontFamily: string;
  titleWeight: number;
  titleTransform: CSSProperties['textTransform'];
  labelTransform: CSSProperties['textTransform'];
  labelSpacing: number;
  // Applied to the artwork itself. The ink plate is already printed, so it only
  // needs a touch of contrast rather than a full conversion.
  imageFilter: string;
  grainOpacity: number;
  vignette: string | null;
  scrim: string;
};

export const STYLES: Record<StyleName, StyleTokens> = {
  editorial: {
    background: '#1F3446',
    accent: '#E1A94B',
    text: '#F6F3E9',
    labelBackground: 'rgba(246,243,233,0.94)',
    labelText: '#1F3446',
    fontFamily: 'Helvetica, Arial, sans-serif',
    titleWeight: 700,
    titleTransform: 'none',
    labelTransform: 'uppercase',
    labelSpacing: 4,
    imageFilter: 'none',
    grainOpacity: 0,
    vignette: null,
    scrim:
      'linear-gradient(180deg, rgba(31,52,70,0.38) 0%, rgba(31,52,70,0) 22%, rgba(31,52,70,0) 58%, rgba(31,52,70,0.66) 100%)',
  },
  ink: {
    background: '#ECE8DD',
    accent: '#AC2420',
    text: '#18181A',
    labelBackground: 'rgba(236,232,221,0.92)',
    labelText: '#18181A',
    fontFamily: 'Georgia, "Times New Roman", serif',
    titleWeight: 700,
    titleTransform: 'none',
    labelTransform: 'uppercase',
    labelSpacing: 3,
    imageFilter: 'contrast(1.06)',
    grainOpacity: 0.12,
    // A printed plate sits on paper, so the edges fall off rather than fade to navy.
    vignette:
      'radial-gradient(ellipse at center, rgba(0,0,0,0) 55%, rgba(24,24,26,0.16) 100%)',
    scrim:
      'linear-gradient(180deg, rgba(236,232,221,0.55) 0%, rgba(236,232,221,0) 26%, rgba(236,232,221,0) 52%, rgba(236,232,221,0.80) 100%)',
  },
};

export const tokensFor = (style?: string): StyleTokens =>
  STYLES[(style as StyleName) in STYLES ? (style as StyleName) : 'editorial'];

// Paper fibre, drawn as noise so the render needs no image asset.
export const GRAIN_URL =
  "url(\"data:image/svg+xml;utf8,<svg xmlns='http://www.w3.org/2000/svg' width='160' height='160'><filter id='n'><feTurbulence type='fractalNoise' baseFrequency='0.9' numOctaves='3'/></filter><rect width='160' height='160' filter='url(%23n)' opacity='0.5'/></svg>\")";
