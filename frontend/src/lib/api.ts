export const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";
const API_KEY = process.env.NEXT_PUBLIC_API_KEY ?? "";

export type Evidence = { text: string | null; page: number | null };
export type Field = {
  value: string | null;
  normalized: string | null;
  confidence: number;
  evidence: Evidence;
  grounded: boolean;
  reason?: string | null;
  corrected?: boolean;
  confirmed?: boolean;
};
export type LineItem = {
  id: number;
  line_no: number;
  description: string | null;
  quantity: string | null;
  unit_price: string | null;
  amount: string | null;
  evidence: Evidence & { confidence?: number };
};
export type VError = {
  id: number;
  rule: string;
  severity: "error" | "warning" | "info";
  field: string | null;
  message: string;
  details: Record<string, unknown>;
};
export type Correction = {
  id: number;
  field: string;
  old_value: Record<string, unknown> | null;
  new_value: Record<string, unknown> | null;
  user: string;
  created_at: string;
};
export type InvoiceSummary = {
  id: string;
  document_id: string;
  page_start: number;
  page_end: number;
  sheet_name: string | null;
  invoice_number: string | null;
  supplier_name: string | null;
  invoice_date: string | null;
  currency: string | null;
  subtotal: string | null;
  tax: string | null;
  total: string | null;
  review_status: "ok" | "needs_review" | "corrected" | "approved";
  min_confidence: number | null;
};
export type Invoice = InvoiceSummary & {
  fields: Record<string, Field>;
  extraction_meta: Record<string, unknown>;
  line_items: LineItem[];
  validation_errors: VError[];
  corrections: Correction[];
};
export type Job = {
  id: string;
  stage: string;
  status: string;
  attempts: number;
  max_attempts: number;
  error_code: string | null;
  error_msg: string | null;
  timings: Record<string, unknown>;
  created_at: string;
};
export type DocumentT = {
  id: string;
  filename: string;
  mime_type: string;
  file_kind: "pdf" | "image" | "spreadsheet";
  size_bytes: number;
  page_count: number | null;
  pages_done: number;
  status: "queued" | "processing" | "completed" | "needs_review" | "failed";
  stage: string | null;
  error_code: string | null;
  error_msg: string | null;
  created_at: string;
  updated_at: string;
  invoice_count?: number;
  needs_review_count?: number;
};
export type Status = { document: DocumentT; progress: number; jobs: Job[] };
export type Results = { document: DocumentT; invoices: Invoice[] };
export type PageT = {
  page_no: number;
  sheet_name: string | null;
  method: string;
  ocr_confidence: number | null;
  text: string;
  meta: { header?: string[]; rows?: string[][]; row_numbers?: number[] };
};
export type UploadResult = {
  filename: string;
  accepted: boolean;
  document_id: string | null;
  duplicate: boolean;
  status: string | null;
  error_code: string | null;
  error: string | null;
};
export type SearchHit = {
  invoice: InvoiceSummary;
  filename: string;
  score: number | null;
  snippet: string | null;
  keyword_rank: number | null;
  vector_rank: number | null;
};
export type ReviewItem = { invoice: InvoiceSummary; filename: string; errors: VError[] };

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  if (API_KEY) headers.set("X-API-Key", API_KEY);
  if (init.body && !(init.body instanceof FormData)) headers.set("Content-Type", "application/json");
  const res = await fetch(`${API_URL}${path}`, { ...init, headers });
  if (!res.ok) {
    let msg = res.statusText;
    try {
      const body = await res.json();
      msg = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail ?? body);
    } catch {}
    throw new ApiError(res.status, msg);
  }
  return res.json() as Promise<T>;
}

export const api = {
  listDocuments: () => request<DocumentT[]>("/documents"),
  status: (id: string) => request<Status>(`/documents/${id}/status`),
  results: (id: string) => request<Results>(`/documents/${id}/results`),
  pages: (id: string) => request<PageT[]>(`/documents/${id}/pages`),
  fileUrl: (id: string) => `${API_URL}/documents/${id}/file${API_KEY ? `?api_key=${encodeURIComponent(API_KEY)}` : ""}`,
  pageImageUrl: (id: string, page: number, width: number, highlight: string | null) => {
    const q = new URLSearchParams({ width: String(Math.round(Math.min(2000, Math.max(200, width)))) });
    if (highlight) q.set("highlight", highlight.slice(0, 500));
    if (API_KEY) q.set("api_key", API_KEY);
    return `${API_URL}/documents/${id}/pages/${page}/image?${q}`;
  },
  fetchFile: async (id: string) => {
    const res = await fetch(`${API_URL}/documents/${id}/file`, { headers: API_KEY ? { "X-API-Key": API_KEY } : {} });
    if (!res.ok) throw new ApiError(res.status, "Could not load file");
    return res.arrayBuffer();
  },
  patchInvoice: (id: string, body: unknown) =>
    request<Invoice>(`/invoices/${id}`, { method: "PATCH", body: JSON.stringify(body) }),
  retryJob: (id: string) => request<Job>(`/jobs/${id}/retry`, { method: "POST" }),
  reviewQueue: () => request<ReviewItem[]>("/review-queue"),
  search: (params: Record<string, string>) => {
    const qs = new URLSearchParams(Object.entries(params).filter(([, v]) => v !== ""));
    return request<{ total: number; results: SearchHit[] }>(`/search?${qs}`);
  },
  stats: () =>
    request<{ documents: Record<string, number>; invoices: Record<string, number>; validation_rules: Record<string, number> }>(
      "/stats",
    ),
};

/** Upload with real per-file byte progress (fetch has no upload progress events). */
export function uploadFile(file: File, onProgress: (p: number) => void): Promise<UploadResult> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `${API_URL}/documents`);
    if (API_KEY) xhr.setRequestHeader("X-API-Key", API_KEY);
    xhr.upload.onprogress = (e) => e.lengthComputable && onProgress(e.loaded / e.total);
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) resolve(JSON.parse(xhr.responseText)[0]);
      else {
        let msg = xhr.statusText;
        try {
          msg = JSON.parse(xhr.responseText).detail ?? msg;
        } catch {}
        reject(new ApiError(xhr.status, msg));
      }
    };
    xhr.onerror = () => reject(new ApiError(0, "Network error: is the API running?"));
    const form = new FormData();
    form.append("files", file);
    xhr.send(form);
  });
}

export const FIELD_LABELS: Record<string, string> = {
  invoice_number: "Invoice number",
  invoice_date: "Invoice date",
  due_date: "Due date",
  supplier_name: "Supplier",
  buyer_name: "Buyer",
  currency: "Currency",
  subtotal: "Subtotal",
  tax: "Tax",
  total: "Total",
};
