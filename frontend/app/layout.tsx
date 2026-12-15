import type {Metadata, Viewport} from 'next';
import './globals.css';
import {Shell} from '@/components/shell';

export const metadata: Metadata = {
  title: 'Football Story Studio',
  description: 'AI-powered illustrated football documentary production studio',
  robots: {index: false, follow: false},
};

export const viewport: Viewport = {
  width: 'device-width',
  initialScale: 1,
  themeColor: '#1F3446',
};

export default function RootLayout({children}: {children: React.ReactNode}) {
  return (
    <html lang="en">
      <body>
        <Shell>{children}</Shell>
      </body>
    </html>
  );
}
