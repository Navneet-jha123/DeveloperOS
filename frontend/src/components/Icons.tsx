/**
 * Inline SVG icon set.
 *
 * No icon package: a dependency for ~30 glyphs is not worth the bytes, and
 * every icon here is a 24×24 stroke path that inherits `currentColor`. They are
 * `aria-hidden` by default and labelled by their parent control.
 */

import type { SVGProps } from "react";

type IconProps = SVGProps<SVGSVGElement> & { size?: number };

function Svg({ size = 16, children, ...rest }: IconProps) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.75}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
      {...rest}
    >
      {children}
    </svg>
  );
}

export const Icon = {
  overview: (p: IconProps) => (
    <Svg {...p}>
      <rect x="3" y="3" width="7.5" height="7.5" rx="1.6" />
      <rect x="13.5" y="3" width="7.5" height="4.5" rx="1.6" />
      <rect x="13.5" y="10.5" width="7.5" height="10.5" rx="1.6" />
      <rect x="3" y="13.5" width="7.5" height="7.5" rx="1.6" />
    </Svg>
  ),
  terminal: (p: IconProps) => (
    <Svg {...p}>
      <rect x="2.5" y="4" width="19" height="16" rx="2.5" />
      <path d="M7 10l2.6 2.4L7 14.8" />
      <path d="M12.4 15h4.2" />
    </Svg>
  ),
  folder: (p: IconProps) => (
    <Svg {...p}>
      <path d="M3 7.2A2.2 2.2 0 015.2 5h3.4l1.9 2.2h8.3A2.2 2.2 0 0121 9.4v8.4A2.2 2.2 0 0118.8 20H5.2A2.2 2.2 0 013 17.8z" />
    </Svg>
  ),
  tasks: (p: IconProps) => (
    <Svg {...p}>
      <path d="M4 6.5l2 2 3.2-3.4" />
      <path d="M4 16.5l2 2 3.2-3.4" />
      <path d="M12.5 6.8h7.5M12.5 16.8H20" />
    </Svg>
  ),
  agents: (p: IconProps) => (
    <Svg {...p}>
      <rect x="4.5" y="7" width="15" height="12" rx="3" />
      <path d="M12 3.2V7" />
      <circle cx="9" cy="12.6" r="1.15" fill="currentColor" stroke="none" />
      <circle cx="15" cy="12.6" r="1.15" fill="currentColor" stroke="none" />
      <path d="M9.6 16h4.8" />
    </Svg>
  ),
  models: (p: IconProps) => (
    <Svg {...p}>
      <path d="M12 3l8 4.2v9.6L12 21l-8-4.2V7.2z" />
      <path d="M12 12l8-4.2M12 12v9M12 12L4 7.8" />
    </Svg>
  ),
  shield: (p: IconProps) => (
    <Svg {...p}>
      <path d="M12 3l7.5 3v6.2c0 4.4-3 7.5-7.5 8.8-4.5-1.3-7.5-4.4-7.5-8.8V6z" />
      <path d="M9 12.2l2.1 2.1 4-4.2" />
    </Svg>
  ),
  activity: (p: IconProps) => (
    <Svg {...p}>
      <path d="M3 12.4h3.6l2.2-6 3.4 12 2.4-8.2 1.7 2.2H21" />
    </Svg>
  ),
  database: (p: IconProps) => (
    <Svg {...p}>
      <ellipse cx="12" cy="6" rx="7.5" ry="3" />
      <path d="M4.5 6v5.6c0 1.65 3.36 3 7.5 3s7.5-1.35 7.5-3V6" />
      <path d="M4.5 11.6v5.6c0 1.65 3.36 3 7.5 3s7.5-1.35 7.5-3v-5.6" />
    </Svg>
  ),
  book: (p: IconProps) => (
    <Svg {...p}>
      <path d="M4 5.5A2.5 2.5 0 016.5 3H19v15.5H6.5A2.5 2.5 0 004 21z" />
      <path d="M4 18.2a2.3 2.3 0 012.3-2.2H19" />
    </Svg>
  ),
  settings: (p: IconProps) => (
    <Svg {...p}>
      <circle cx="12" cy="12" r="3.1" />
      <path d="M12 2.6v2.2M12 19.2v2.2M4.4 4.4l1.6 1.6M18 18l1.6 1.6M2.6 12h2.2M19.2 12h2.2M4.4 19.6L6 18M18 6l1.6-1.6" />
    </Svg>
  ),
  refresh: (p: IconProps) => (
    <Svg {...p}>
      <path d="M20 12a8 8 0 10-2.6 5.9" />
      <path d="M20 5.5V12h-6.2" />
    </Svg>
  ),
  search: (p: IconProps) => (
    <Svg {...p}>
      <circle cx="10.8" cy="10.8" r="6.3" />
      <path d="M15.6 15.6L21 21" />
    </Svg>
  ),
  bell: (p: IconProps) => (
    <Svg {...p}>
      <path d="M18 15.6V10a6 6 0 10-12 0v5.6L4.4 18h15.2z" />
      <path d="M9.6 20.4a2.6 2.6 0 004.8 0" />
    </Svg>
  ),
  chevronDown: (p: IconProps) => (
    <Svg {...p}>
      <path d="M6 9.4l6 6 6-6" />
    </Svg>
  ),
  chevronRight: (p: IconProps) => (
    <Svg {...p}>
      <path d="M9.4 6l6 6-6 6" />
    </Svg>
  ),
  chevronLeft: (p: IconProps) => (
    <Svg {...p}>
      <path d="M14.6 6l-6 6 6 6" />
    </Svg>
  ),
  close: (p: IconProps) => (
    <Svg {...p}>
      <path d="M6.5 6.5l11 11M17.5 6.5l-11 11" />
    </Svg>
  ),
  check: (p: IconProps) => (
    <Svg {...p}>
      <path d="M4.8 12.6l4.6 4.6 9.8-10.4" />
    </Svg>
  ),
  alert: (p: IconProps) => (
    <Svg {...p}>
      <path d="M12 3.8l9 15.4H3z" />
      <path d="M12 9.4v4.4M12 17h.01" />
    </Svg>
  ),
  info: (p: IconProps) => (
    <Svg {...p}>
      <circle cx="12" cy="12" r="8.6" />
      <path d="M12 11v5.4M12 7.9h.01" />
    </Svg>
  ),
  play: (p: IconProps) => (
    <Svg {...p}>
      <path d="M8 5.2l10.4 6.8L8 18.8z" />
    </Svg>
  ),
  stop: (p: IconProps) => (
    <Svg {...p}>
      <rect x="6.2" y="6.2" width="11.6" height="11.6" rx="2" />
    </Svg>
  ),
  send: (p: IconProps) => (
    <Svg {...p}>
      <path d="M20.5 3.5L10.8 13.2" />
      <path d="M20.5 3.5l-6.2 17-3.5-7.3L3.5 9.7z" />
    </Svg>
  ),
  logout: (p: IconProps) => (
    <Svg {...p}>
      <path d="M14.5 4.5H6.8A1.8 1.8 0 005 6.3v11.4a1.8 1.8 0 001.8 1.8h7.7" />
      <path d="M17.6 8.6L21 12l-3.4 3.4M21 12h-9.2" />
    </Svg>
  ),
  user: (p: IconProps) => (
    <Svg {...p}>
      <circle cx="12" cy="8.4" r="3.7" />
      <path d="M4.8 20.2a7.4 7.4 0 0114.4 0" />
    </Svg>
  ),
  phone: (p: IconProps) => (
    <Svg {...p}>
      <rect x="7" y="2.8" width="10" height="18.4" rx="2.4" />
      <path d="M10.6 5.4h2.8" />
    </Svg>
  ),
  laptop: (p: IconProps) => (
    <Svg {...p}>
      <rect x="4.2" y="5" width="15.6" height="10.4" rx="1.8" />
      <path d="M2.4 18.6h19.2" />
    </Svg>
  ),
  cpu: (p: IconProps) => (
    <Svg {...p}>
      <rect x="7" y="7" width="10" height="10" rx="2" />
      <path d="M10.4 2.8v2.4M13.6 2.8v2.4M10.4 18.8v2.4M13.6 18.8v2.4M2.8 10.4h2.4M2.8 13.6h2.4M18.8 10.4h2.4M18.8 13.6h2.4" />
    </Svg>
  ),
  clock: (p: IconProps) => (
    <Svg {...p}>
      <circle cx="12" cy="12" r="8.6" />
      <path d="M12 7.4V12l3.2 2" />
    </Svg>
  ),
  plus: (p: IconProps) => (
    <Svg {...p}>
      <path d="M12 5v14M5 12h14" />
    </Svg>
  ),
  external: (p: IconProps) => (
    <Svg {...p}>
      <path d="M14 4h6v6" />
      <path d="M20 4l-8.4 8.4" />
      <path d="M18.4 14.6v4.2A1.8 1.8 0 0116.6 20.6H5.8A1.8 1.8 0 014 18.8V8a1.8 1.8 0 011.8-1.8h4.2" />
    </Svg>
  ),
  filter: (p: IconProps) => (
    <Svg {...p}>
      <path d="M3.6 5.4h16.8L14 12.8v6.2l-4 1.6v-7.8z" />
    </Svg>
  ),
  dot: (p: IconProps) => (
    <Svg {...p}>
      <circle cx="12" cy="12" r="4" fill="currentColor" stroke="none" />
    </Svg>
  ),
  sidebar: (p: IconProps) => (
    <Svg {...p}>
      <rect x="3" y="4.4" width="18" height="15.2" rx="2.2" />
      <path d="M9.4 4.4v15.2" />
    </Svg>
  ),
  moon: (p: IconProps) => (
    <Svg {...p}>
      <path d="M20 14.4A8.4 8.4 0 019.6 4a8.6 8.6 0 1010.4 10.4z" />
    </Svg>
  ),
  sun: (p: IconProps) => (
    <Svg {...p}>
      <circle cx="12" cy="12" r="4.2" />
      <path d="M12 2.8v2.4M12 18.8v2.4M4.2 12H6.6M17.4 12h2.4M5.9 5.9l1.7 1.7M16.4 16.4l1.7 1.7M5.9 18.1l1.7-1.7M16.4 7.6l1.7-1.7" />
    </Svg>
  ),
  archive: (p: IconProps) => (
    <Svg {...p}>
      <rect x="3" y="4.4" width="18" height="4.2" rx="1.4" />
      <path d="M4.8 8.6v10.2A1.8 1.8 0 006.6 20.6h10.8a1.8 1.8 0 001.8-1.8V8.6" />
      <path d="M9.6 12.6h4.8" />
    </Svg>
  ),
  copy: (p: IconProps) => (
    <Svg {...p}>
      <rect x="8.4" y="8.4" width="11.4" height="11.4" rx="2" />
      <path d="M15.6 5.4A2 2 0 0013.6 3.4H6.2a2.8 2.8 0 00-2.8 2.8v7.4a2 2 0 002 2" />
    </Svg>
  ),
  download: (p: IconProps) => (
    <Svg {...p}>
      <path d="M12 3.8v11" />
      <path d="M7.6 10.6L12 15l4.4-4.4" />
      <path d="M4.6 19.2h14.8" />
    </Svg>
  ),
  key: (p: IconProps) => (
    <Svg {...p}>
      <circle cx="8.2" cy="15.8" r="3.6" />
      <path d="M10.8 13.2L20 4M17 7l2.4 2.4M14.6 9.4l2.4 2.4" />
    </Svg>
  ),
  zap: (p: IconProps) => (
    <Svg {...p}>
      <path d="M13.4 2.8L5 13.6h5.6l-1 7.6 8.4-10.8h-5.6z" />
    </Svg>
  ),
  layers: (p: IconProps) => (
    <Svg {...p}>
      <path d="M12 3.2l8.4 4.4L12 12 3.6 7.6z" />
      <path d="M3.6 12.4L12 16.8l8.4-4.4" />
      <path d="M3.6 16.8L12 21.2l8.4-4.4" />
    </Svg>
  ),
  branch: (p: IconProps) => (
    <Svg {...p}>
      <circle cx="6.6" cy="5.6" r="2.4" />
      <circle cx="6.6" cy="18.4" r="2.4" />
      <circle cx="17.4" cy="8.4" r="2.4" />
      <path d="M6.6 8v8M17.4 10.8c0 3.2-3 4.4-6 4.6" />
    </Svg>
  ),
};

export type IconName = keyof typeof Icon;
