// Compute the exact rendered pixel rectangle of the active slide/PDF/video
// inside `hostEl`, accounting for `object-fit: contain` letterboxing margins.
// Coordinates returned are relative to `hostEl`'s top-left corner.

export function getRenderedMediaRect(hostEl) {
  const hr = hostEl.getBoundingClientRect();
  const hw = Math.max(1, hr.width);
  const hh = Math.max(1, hr.height);

  const media = hostEl.querySelector('#sr-board-media img, #sr-board-media video, #sr-board-media canvas');
  if (!media) return { left: 0, top: 0, width: hw, height: hh };

  const mr = media.getBoundingClientRect();
  if (mr.width < 10 || mr.height < 10) return { left: 0, top: 0, width: hw, height: hh };

  const natW = media.naturalWidth || media.videoWidth || media.width || mr.width;
  const natH = media.naturalHeight || media.videoHeight || media.height || mr.height;
  if (!natW || !natH) {
    return { left: mr.left - hr.left, top: mr.top - hr.top, width: mr.width, height: mr.height };
  }

  const elemAspect = mr.width / mr.height;
  const natAspect = natW / natH;
  let rw = mr.width;
  let rh = mr.height;
  if (natAspect > elemAspect) {
    rh = mr.width / natAspect;
  } else {
    rw = mr.height * natAspect;
  }
  const left = (mr.left - hr.left) + (mr.width - rw) / 2;
  const top = (mr.top - hr.top) + (mr.height - rh) / 2;
  return { left, top, width: Math.max(1, rw), height: Math.max(1, rh) };
}
