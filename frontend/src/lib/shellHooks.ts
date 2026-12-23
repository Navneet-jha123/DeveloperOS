/** Shell-level hooks, kept out of components.tsx so fast refresh stays intact. */

import { usePersistentState, useHotkey } from "./hooks";

/** Keyboard shortcuts owned by the app shell rather than a single screen. */
export function useShellHotkeys({
  onOpenPalette,
  onClosePalette,
  paletteOpen,
}: {
  onOpenPalette: () => void;
  onClosePalette: () => void;
  paletteOpen: boolean;
}): void {
  useHotkey({ key: "k", meta: true }, () => {
    if (paletteOpen) onClosePalette();
    else onOpenPalette();
  });

  // `/` is the familiar "search" convention when nothing is focused. The hook
  // ignores keystrokes inside inputs, so it cannot hijack typing.
  useHotkey({ key: "/" }, () => {
    if (!paletteOpen) onOpenPalette();
  });
}

/** Persisted sidebar collapse state. */
export function useSidebarState(): [boolean, (next: boolean) => void] {
  const [collapsed, setCollapsed] = usePersistentState("developer-os.sidebarCollapsed", false);
  return [collapsed, setCollapsed];
}
