import { Store } from '@tanstack/store';
import { useStore } from '@tanstack/react-store';

export interface DubInputOptions {
  separateBackground?: boolean;
  subtitlesInTarget?: boolean;
  translatedCaptions?: File;
  narrationWanted?: boolean;
  /** The subtitles are a plain script, to be timed over the media. */
  script?: boolean;
}

const PREFERENCES_KEY = 'voicestudio.dub.input-options.v1';
function readPreferences(): Pick<DubInputOptions, 'separateBackground'> {
  try {
    const saved = JSON.parse(localStorage.getItem(PREFERENCES_KEY) || '{}');
    // Keep the background unless the user chose voice only (the backend default too).
    return { separateBackground: saved.separateBackground !== false };
  } catch {
    return {};
  }
}

export interface DubInputSelection extends Omit<DubInputOptions, 'script'> {
  /** Text to read over the media; set (even empty) while that choice is on. */
  script?: string;
  media?: File;
  captions?: File;
  profileId: string;
  submitting: boolean;
  step?: number;
  srtChoice?: boolean;
  srtLanguageChosen?: boolean;
}

// Files cannot be restored from JSON. Keep the pending selection in memory so
// changing workspace or refetching voices cannot silently discard it.
export const dubInputSelection = new Store<DubInputSelection>({
  ...readPreferences(),
  profileId: '',
  submitting: false,
});

/** True while a saved project is being fetched to replace the workspace. */
export const dubProjectOpening = new Store(false);
export const useDubProjectOpening = () => useStore(dubProjectOpening, (opening) => opening);

export function useHasStagedDubInputs(): boolean {
  return useStore(dubInputSelection, ({ media, captions, translatedCaptions }) =>
    Boolean(media || captions || translatedCaptions),
  );
}

export function setDubInputSelection(patch: Partial<DubInputSelection>) {
  dubInputSelection.setState((current) => ({ ...current, ...patch }));
  if (patch.separateBackground !== undefined) {
    try {
      localStorage.setItem(
        PREFERENCES_KEY,
        JSON.stringify({ separateBackground: patch.separateBackground }),
      );
    } catch {
      /* Selection still works without storage. */
    }
  }
}

/** Whether a script holds anything that can be spoken. */
export const isSpeakableScript = (script?: string) => /[\p{L}\p{N}]/u.test(script ?? '');

export const dubScriptFile = (script: string) =>
  new File([script], 'script.txt', { type: 'text/plain' });

export function clearDubInputFiles() {
  setDubInputSelection({
    script: undefined,
    media: undefined,
    captions: undefined,
    translatedCaptions: undefined,
    profileId: '',
    narrationWanted: undefined,
    subtitlesInTarget: undefined,
    step: 0,
    srtChoice: undefined,
    srtLanguageChosen: false,
  });
}

export type PrepareInputResult = void | boolean | Promise<void | boolean>;

export async function submitDubInput(
  onFile: (
    file: File,
    subtitles?: File,
    profileId?: string,
    options?: DubInputOptions,
  ) => PrepareInputResult,
  onSubtitles: (file: File, profileId?: string, options?: DubInputOptions) => PrepareInputResult,
) {
  const selected = dubInputSelection.state;
  if (selected.submitting || (!selected.media && !selected.captions)) return false;
  setDubInputSelection({ submitting: true });
  try {
    if (selected.media && selected.script !== undefined) {
      if (!isSpeakableScript(selected.script)) return false;
      const narrated = await onFile(
        selected.media,
        dubScriptFile(selected.script),
        selected.profileId,
        {
          script: true,
          subtitlesInTarget: true,
          narrationWanted: false,
          separateBackground: selected.separateBackground !== false,
        },
      );
      if (
        narrated === true &&
        dubInputSelection.state.media === selected.media &&
        dubInputSelection.state.script === selected.script
      )
        clearDubInputFiles();
      return narrated === true;
    }
    const subtitleOptions = {
      ...(selected.translatedCaptions && !selected.subtitlesInTarget && selected.captions
        ? { translatedCaptions: selected.translatedCaptions }
        : {}),
      subtitlesInTarget: selected.subtitlesInTarget === true,
      narrationWanted: selected.narrationWanted === true,
    };
    const accepted = selected.media
      ? await onFile(selected.media, selected.captions, selected.profileId, {
          ...subtitleOptions,
          separateBackground: selected.separateBackground !== false,
        })
      : await onSubtitles(selected.captions!, selected.profileId, subtitleOptions);
    // Only a confirmed handoff may consume these files. A busy/rejected or
    // failed attempt keeps them; a later selection is never cleared by an old run.
    if (
      accepted === true &&
      dubInputSelection.state.media === selected.media &&
      dubInputSelection.state.translatedCaptions === selected.translatedCaptions &&
      dubInputSelection.state.captions === selected.captions &&
      dubInputSelection.state.profileId === selected.profileId &&
      dubInputSelection.state.narrationWanted === selected.narrationWanted
    ) {
      clearDubInputFiles();
    }
    return accepted === true;
  } finally {
    setDubInputSelection({ submitting: false });
  }
}
