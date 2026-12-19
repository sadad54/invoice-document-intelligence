"use client";

import { useQuery } from "@tanstack/react-query";
import { useEffect, useMemo, useRef, useState } from "react";
import { api, type DocumentT, type PageT } from "@/lib/api";


/**
 * Left side of the detail page. PDF pages are rendered server-side by PyMuPDF with the evidence boxed in place,
 * PNG/JPEG show as images,
 * TIFF and spreadsheets from the parsed pages (browsers can't display TIFF; sheets show as a table).
 */
export default function DocumentViewer({
  doc,
  pages,
  page,
  setPage,
  evidence,
}: {
  doc: DocumentT;
  pages: PageT[];
  page: number;
  setPage: (p: number) => void;
  evidence: string | null;
}) {
  const box = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(600);
  const numPages = doc.page_count ?? pages.length;
  const [showText, setShowText] = useState(false);
  const isPdf = doc.file_kind === "pdf";
  const isBrowserImage = doc.file_kind === "image" && doc.mime_type !== "image/tiff";

  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const ro = new ResizeObserver(() => setWidth(Math.max(300, el.clientWidth - 2)));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const file = useQuery({
    queryKey: ["file", doc.id],
    queryFn: () => api.fetchFile(doc.id),
    enabled: isBrowserImage,
    staleTime: Infinity,
  });
  const imgUrl = useMemo(
    () => (isBrowserImage && file.data ? URL.createObjectURL(new Blob([file.data], { type: doc.mime_type })) : null),
    [file.data, isBrowserImage, doc.mime_type],
  );
  useEffect(() => () => {
    if (imgUrl) URL.revokeObjectURL(imgUrl);
  }, [imgUrl]);

  const current = pages.find((p) => p.page_no === page);
  const total = Math.max(numPages || 0, pages.length);

  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center justify-between gap-2 border-b border-slate-200 px-3 py-2 text-sm">
        <div className="flex items-center gap-1">
          <button className="rounded px-2 py-1 hover:bg-slate-100 disabled:opacity-40" disabled={page <= 1} onClick={() => setPage(page - 1)}>
            ‹
          </button>
          <span className="tabular-nums">
            {doc.file_kind === "spreadsheet" ? `Sheet ${page} of ${total}` : `Page ${page} of ${total}`}
          </span>
          <button className="rounded px-2 py-1 hover:bg-slate-100 disabled:opacity-40" disabled={page >= total} onClick={() => setPage(page + 1)}>
            ›
          </button>
        </div>
        <div className="flex items-center gap-3 text-xs text-slate-500">
          {current && (
            <span>
              {current.method === "ocr" ? `OCR · confidence ${current.ocr_confidence?.toFixed(2)}` : current.method.replace("_", " ")}
              {current.sheet_name ? ` · ${current.sheet_name}` : ""}
            </span>
          )}
          {doc.file_kind !== "spreadsheet" && (
            <button className="rounded border border-slate-300 px-2 py-0.5 hover:bg-slate-50" onClick={() => setShowText((v) => !v)}>
              {showText ? "Show page" : "Show extracted text"}
            </button>
          )}
          <a href={api.fileUrl(doc.id)} target="_blank" rel="noreferrer" className="text-blue-700 hover:underline">
            Original
          </a>
        </div>
      </div>
      {evidence && (
        <div className="border-b border-yellow-200 bg-yellow-50 px-3 py-1.5 text-xs text-yellow-900">
          Evidence: <span className="font-mono">{evidence}</span>
        </div>
      )}
      <div ref={box} className="flex-1 overflow-auto bg-slate-100 p-2">
        {showText || (!isPdf && !isBrowserImage && doc.file_kind !== "spreadsheet") ? (
          <PageText text={current?.text ?? ""} evidence={evidence} />
        ) : doc.file_kind === "spreadsheet" ? (
          <SheetTable page={current} evidence={evidence} />
        ) : file.isError ? (
          <div className="p-6 text-sm text-red-700">Could not load the original file.</div>
        ) : isPdf ? (
          // eslint-disable-next-line @next/next/no-img-element
          <img
            key={`${page}:${evidence ?? ""}`}
            src={api.pageImageUrl(doc.id, page, Math.min(width - 16, 1400), evidence)}
            alt={`Page ${page}`}
            className="mx-auto max-w-full bg-white shadow"
          />
        ) : isBrowserImage && imgUrl ? (
          // eslint-disable-next-line @next/next/no-img-element
          <img src={imgUrl} alt={doc.filename} className="mx-auto max-w-full bg-white shadow" />
        ) : (
          <div className="p-6 text-sm text-slate-500">Loading…</div>
        )}
      </div>
    </div>
  );
}

function PageText({ text, evidence }: { text: string; evidence: string | null }) {
  const lines = text.split("\n");
  const ev = evidence?.toLowerCase().replace(/\s+/g, "") ?? "";
  return (
    <pre className="mx-auto max-w-3xl bg-white p-4 font-mono text-xs leading-relaxed whitespace-pre-wrap shadow">
      {lines.map((l, i) => {
        const n = l.toLowerCase().replace(/\s+/g, "");
        const hit = ev && n && (n.includes(ev) || (n.length > 3 && ev.includes(n)));
        return (
          <div key={i} className={hit ? "bg-yellow-200" : undefined}>
            {l || "\u00a0"}
          </div>
        );
      })}
    </pre>
  );
}

function SheetTable({ page, evidence }: { page?: PageT; evidence: string | null }) {
  if (!page) return null;
  const header = page.meta.header ?? [];
  const rows = page.meta.rows ?? [];
  const rowNos = page.meta.row_numbers ?? [];
  const m = evidence?.match(/row (\d+)/);
  const hitRow = m ? Number(m[1]) : null;
  return (
    <div className="overflow-auto bg-white shadow">
      <table className="w-full text-xs">
        <thead className="sticky top-0 bg-slate-100">
          <tr>
            <th className="px-2 py-1 text-left text-slate-400">#</th>
            {header.map((h, i) => (
              <th key={i} className="px-2 py-1 text-left font-medium">
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={i} className={rowNos[i] === hitRow ? "bg-yellow-200" : i % 2 ? "bg-slate-50" : ""}>
              <td className="px-2 py-1 text-slate-400">{rowNos[i]}</td>
              {r.map((c, j) => (
                <td key={j} className="px-2 py-1 whitespace-nowrap">
                  {c}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
