import { useState } from "react";
import { Button } from "./ui.jsx";

/** `pages` limits it to the pages of one bill in a longer file. */
export default function DocumentPreview({ document, pages }) {
  const list = pages?.length ? pages : Array.from({ length: document.page_count }, (_, i) => i + 1);
  const [index, setIndex] = useState(0);
  const page = list[index];
  const [zoom, setZoom] = useState(100);
  const [failed, setFailed] = useState(false);
  const go = (n) => { setFailed(false); setIndex(n); };
  return (
    <div className="flex h-full flex-col rounded-xl border border-slate-200 bg-white">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 p-3 text-sm">
        <span className="min-w-0 truncate font-medium" title={document.original_filename}>{document.original_filename}</span>
        <span className="flex items-center gap-2">
          {list.length > 1 && <>
            <Button kind="secondary" aria-label="Previous page" disabled={index === 0} onClick={() => go(index - 1)}>‹</Button>
            {index + 1} / {list.length}
            <Button kind="secondary" aria-label="Next page" disabled={index === list.length - 1} onClick={() => go(index + 1)}>›</Button>
          </>}
          <Button kind="secondary" aria-label="Zoom out" disabled={zoom <= 100} onClick={() => setZoom(zoom - 50)}>−</Button>
          <Button kind="secondary" aria-label="Zoom in" disabled={zoom >= 300} onClick={() => setZoom(zoom + 50)}>+</Button>
          <a href={`/api/v1/documents/${document.id}/file`} className="text-indigo-700 hover:underline">Download</a>
        </span>
      </div>
      <div className="h-[70vh] overflow-auto bg-slate-200 p-2 lg:h-auto lg:flex-1">
        {failed
          ? <p className="p-8 text-center text-sm text-slate-700">The page could not be shown.</p>
          : <img key={page} src={`/api/v1/documents/${document.id}/pages/${page}`} alt={`Page ${page} of the original document`}
              style={{ width: `${zoom}%`, maxWidth: "none" }} onError={() => setFailed(true)} />}
      </div>
    </div>
  );
}
