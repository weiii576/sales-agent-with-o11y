const FORWARDED_ENDPOINTS = new Set(["chat", "feedback", "escalate"]);
const FORWARDED_RESPONSE_HEADERS = [
  "content-type",
  "cache-control",
  "retry-after",
  "x-accel-buffering",
];

export async function POST(
  request: Request,
  context: { params: Promise<{ endpoint: string }> },
): Promise<Response> {
  const { endpoint } = await context.params;
  if (!FORWARDED_ENDPOINTS.has(endpoint)) {
    return new Response(null, { status: 404 });
  }
  const apiOrigin = process.env.API_ORIGIN ?? "http://localhost:8000";
  let upstream: Response;
  try {
    upstream = await fetch(new URL(`/api/${endpoint}`, apiOrigin), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: await request.text(),
      signal: request.signal,
      cache: "no-store",
    });
  } catch {
    return Response.json(
      { detail: "the chat API is unreachable" },
      { status: 502 },
    );
  }
  const headers = new Headers();
  for (const name of FORWARDED_RESPONSE_HEADERS) {
    const value = upstream.headers.get(name);
    if (value !== null) headers.set(name, value);
  }
  return new Response(upstream.body, { status: upstream.status, headers });
}
