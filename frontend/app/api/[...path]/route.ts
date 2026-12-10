import { NextRequest, NextResponse } from "next/server";

const BACKEND_BASE = (process.env.BACKEND_INTERNAL_URL || "http://127.0.0.1:8000").replace(/\/+$/, "");

async function proxyRequest(
  req: NextRequest,
  context: { params: Promise<{ path: string[] }> },
): Promise<Response> {
  const { path } = await context.params;
  const targetUrl = `${BACKEND_BASE}/api/${path.join("/")}${req.nextUrl.search}`;

  const forwardHeaders = new Headers();
  const passthroughHeaders = [
    "accept",
    "content-type",
    "cookie",
    "origin",
    "x-csrf-token",
    "x-request-id",
    "x-internal-token",
    "authorization",
  ];
  for (const name of passthroughHeaders) {
    const val = req.headers.get(name);
    if (val) {
      forwardHeaders.set(name, val);
    }
  }

  const hasBody = !["GET", "HEAD"].includes(req.method.toUpperCase());
  const init: RequestInit & { duplex?: "half" } = {
    method: req.method,
    headers: forwardHeaders,
    redirect: "manual",
  };
  if (hasBody && req.body) {
    init.body = req.body;
    init.duplex = "half";
  }

  try {
    const upstream = await fetch(targetUrl, init);
    const respHeaders = new Headers();
    const copyHeaders = [
      "content-type",
      "content-disposition",
      "cache-control",
      "x-request-id",
      "location",
    ];
    for (const name of copyHeaders) {
      const val = upstream.headers.get(name);
      if (val) {
        respHeaders.set(name, val);
      }
    }

    const setCookies =
      typeof upstream.headers.getSetCookie === "function"
        ? upstream.headers.getSetCookie()
        : [];
    for (const cookieVal of setCookies) {
      respHeaders.append("set-cookie", cookieVal);
    }

    return new Response(upstream.body, {
      status: upstream.status,
      headers: respHeaders,
    });
  } catch {
    return NextResponse.json(
      {
        error_code: "backend_unreachable",
        message: "GRABPIC backend API is unreachable",
      },
      { status: 502 },
    );
  }
}

export async function GET(req: NextRequest, ctx: { params: Promise<{ path: string[] }> }) {
  return proxyRequest(req, ctx);
}

export async function POST(req: NextRequest, ctx: { params: Promise<{ path: string[] }> }) {
  return proxyRequest(req, ctx);
}

export async function PUT(req: NextRequest, ctx: { params: Promise<{ path: string[] }> }) {
  return proxyRequest(req, ctx);
}

export async function PATCH(req: NextRequest, ctx: { params: Promise<{ path: string[] }> }) {
  return proxyRequest(req, ctx);
}

export async function DELETE(req: NextRequest, ctx: { params: Promise<{ path: string[] }> }) {
  return proxyRequest(req, ctx);
}
