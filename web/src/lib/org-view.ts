export type OrgView = { x: number; y: number; k: number };
export type Box = { left: number; top: number; right: number; bottom: number };
export type Limits = { pad: number; floor: number; ceil: number };

const SMALLEST_PORT = 240;

function axis(size: number, port: number, pad: number, k: number, focus: Box[], start: (box: Box) => number, end: (box: Box) => number): number {
  if (size * k <= port - pad * 2) return (port - size * k) / 2;
  const inside = (offset: number) => Math.min(pad, Math.max(port - pad - size * k, offset));
  if (!focus.length) return inside(pad);
  const root = focus[0];
  const viewer = focus[focus.length - 1];
  const low = Math.min(...focus.map(start));
  const high = Math.max(...focus.map(end));
  if ((high - low) * k <= port - pad * 2) {
    let offset = inside(port / 2 - ((low + high) / 2) * k);
    if (offset + start(root) * k < pad) offset = pad - start(root) * k;
    if (offset + end(root) * k > port - pad) offset = port - pad - end(root) * k;
    return offset;
  }
  const towardRoot = start(root) < start(viewer) ? port - pad - end(viewer) * k : pad - start(viewer) * k;
  return inside(towardRoot);
}

export function frameView(content: { width: number; height: number }, port: { w: number; h: number }, limits: Limits, focus: Box[]): OrgView {
  const { pad, floor, ceil } = limits;
  const fitted = Math.min(ceil, (port.w - pad * 2) / content.width, (port.h - pad * 2) / content.height);
  const k = Math.min(ceil, Math.max(floor, fitted));
  return {
    k,
    x: axis(content.width, port.w, pad, k, focus, (box) => box.left, (box) => box.right),
    y: axis(content.height, port.h, pad, k, focus, (box) => box.top, (box) => box.bottom),
  };
}

export function visiblePort(element: { w: number; h: number; top: number }, windowHeight: number): { w: number; h: number } {
  const shown = windowHeight - Math.max(0, element.top);
  return { w: element.w, h: Math.min(element.h, Math.max(SMALLEST_PORT, shown)) };
}
