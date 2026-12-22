import type { Citation } from "./events";

const MARKER = /(\[K\d+\])/;

type MarkdownNode = {
  type: string;
  value?: string;
  children?: MarkdownNode[];
  data?: { hName: string; hProperties: Record<string, string> };
};

export function remarkCitationMarkers(knownMarkers: ReadonlySet<string>) {
  const chipOrText = (part: string): MarkdownNode => {
    const marker = part.slice(1, -1);
    if (!MARKER.test(part) || !knownMarkers.has(marker)) {
      return { type: "text", value: part };
    }
    return {
      type: "citationMarker",
      data: { hName: "sup", hProperties: { dataCitation: marker } },
      children: [{ type: "text", value: part }],
    };
  };

  const withChips = (node: MarkdownNode): MarkdownNode[] => {
    if (node.type === "text" && node.value !== undefined) {
      return node.value.split(MARKER).filter(Boolean).map(chipOrText);
    }
    if (node.children !== undefined) {
      node.children = node.children.flatMap(withChips);
    }
    return [node];
  };

  return () => (tree: MarkdownNode) => {
    withChips(tree);
  };
}

export type CitedSource = { title: string; markers: string[] };

export function citedSources(citations: readonly Citation[]): CitedSource[] {
  const markersByTitle = new Map<string, string[]>();
  for (const citation of citations) {
    const markers = markersByTitle.get(citation.title) ?? [];
    if (!markers.includes(citation.marker)) markers.push(citation.marker);
    markersByTitle.set(citation.title, markers);
  }
  return [...markersByTitle].map(([title, markers]) => ({ title, markers }));
}
