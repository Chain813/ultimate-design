import { create } from "zustand";
import { useLayoutStore } from "./layoutStore";

export interface ArtifactRecord {
  id: string;
  title: string;
  mimeType: string;
  content?: string;
  url?: string;
  version: number;
  updatedAt: number;
}

interface ArtifactStoreState {
  artifacts: Record<string, ArtifactRecord>;
  upsertArtifact: (
    input: Omit<ArtifactRecord, "version" | "updatedAt"> & { version?: number },
    openInDock?: boolean,
  ) => ArtifactRecord;
  removeArtifact: (id: string) => void;
}

export const useArtifactStore = create<ArtifactStoreState>((set, get) => ({
  artifacts: {},

  upsertArtifact: (input, openInDock = true) => {
    const existing = get().artifacts[input.id];
    const next: ArtifactRecord = {
      ...input,
      version: input.version ?? (existing ? existing.version + 1 : 1),
      updatedAt: Date.now(),
    };
    set((state) => ({
      artifacts: { ...state.artifacts, [next.id]: next },
    }));
    if (openInDock) {
      useLayoutStore.getState().openAuxTab({
        id: `artifact:${next.id}`,
        kind: "artifacts",
        title: next.title,
        closable: true,
        artifactId: next.id,
      });
    }
    return next;
  },

  removeArtifact: (id) =>
    set((state) => {
      if (!(id in state.artifacts)) return state;
      const copy = { ...state.artifacts };
      delete copy[id];
      return { artifacts: copy };
    }),
}));
