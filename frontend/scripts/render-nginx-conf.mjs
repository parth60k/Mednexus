#!/usr/bin/env node
/**
 * Validated Nginx configuration renderer for MEDNEXUS frontend deployments.
 *
 * Supports both:
 *   1. Same-origin deployments (VITE_API_BASE_URL unset or relative e.g. "/api")
 *      -> connect-src 'self'
 *   2. Separate-origin deployments (VITE_API_BASE_URL="https://api.example.org/api")
 *      -> connect-src 'self' https://api.example.org
 *
 * Strictly rejects wildcards, non-HTTP(S) schemes, credentials, and header-injection characters.
 */

import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const DANGEROUS_CHARS = /[\s;,'"`\\*<>\r\n]/;

/**
 * Validate an API base URL and extract a single safe CSP origin, or null for same-origin.
 * Throws an Error if the value is malformed, uses a wildcard, or uses an unsupported scheme.
 */
export function resolveApiOriginForCsp(rawApiBaseUrl) {
  if (rawApiBaseUrl === undefined || rawApiBaseUrl === null) {
    return null;
  }
  const trimmed = String(rawApiBaseUrl).trim();
  if (!trimmed || trimmed.startsWith("/")) {
    return null;
  }
  if (DANGEROUS_CHARS.test(trimmed)) {
    throw new Error(
      `Invalid VITE_API_BASE_URL for CSP: contains disallowed characters or wildcard ("${trimmed}").`,
    );
  }

  let parsed;
  try {
    parsed = new URL(trimmed);
  } catch {
    throw new Error(`Invalid VITE_API_BASE_URL for CSP: not a valid URL ("${trimmed}").`);
  }

  if (parsed.protocol !== "https:" && parsed.protocol !== "http:") {
    throw new Error(
      `Invalid VITE_API_BASE_URL for CSP: protocol must be http: or https: (got "${parsed.protocol}").`,
    );
  }
  if (parsed.username || parsed.password) {
    throw new Error("Invalid VITE_API_BASE_URL for CSP: embedded credentials are not allowed.");
  }
  if (!parsed.hostname || parsed.hostname.includes("*")) {
    throw new Error("Invalid VITE_API_BASE_URL for CSP: wildcard or empty hostname is not allowed.");
  }

  return parsed.origin;
}

/**
 * Build the strict Content-Security-Policy header value.
 */
export function buildCspHeader(rawApiBaseUrl) {
  const apiOrigin = resolveApiOriginForCsp(rawApiBaseUrl);
  const connectSrc = apiOrigin ? `'self' ${apiOrigin}` : "'self'";
  return [
    "default-src 'self'",
    "script-src 'self'",
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data: https://*.tile.openstreetmap.org",
    "font-src 'self' data:",
    `connect-src ${connectSrc}`,
    "object-src 'none'",
    "frame-ancestors 'none'",
    "base-uri 'self'",
    "form-action 'self'",
  ].join("; ");
}

/**
 * Render the complete production Nginx server configuration.
 */
export function renderNginxConfig(rawApiBaseUrl) {
  const csp = buildCspHeader(rawApiBaseUrl);
  return `server {
    listen 80;
    server_name _;

    root /usr/share/nginx/html;
    index index.html;

    add_header X-Content-Type-Options "nosniff" always;
    add_header X-Frame-Options "DENY" always;
    add_header Referrer-Policy "strict-origin-when-cross-origin" always;
    add_header Permissions-Policy "camera=(), microphone=(), geolocation=()" always;
    add_header Content-Security-Policy "${csp}" always;

    # SPA fallback so React Router paths (/login, /app/overview, etc.) work on reload
    location / {
        try_files $uri $uri/ /index.html;
    }

    location /assets/ {
        expires 7d;
        add_header Cache-Control "public, immutable";
    }
}
`;
}

function main() {
  const args = process.argv.slice(2);
  let apiBaseUrl = process.env.VITE_API_BASE_URL ?? "/api";
  let outPath = null;

  for (let i = 0; i < args.length; i += 1) {
    if (args[i] === "--api-base-url" && i + 1 < args.length) {
      apiBaseUrl = args[i + 1];
      i += 1;
    } else if (args[i] === "--out" && i + 1 < args.length) {
      outPath = args[i + 1];
      i += 1;
    }
  }

  const rendered = renderNginxConfig(apiBaseUrl);
  if (outPath) {
    fs.mkdirSync(path.dirname(path.resolve(outPath)), { recursive: true });
    fs.writeFileSync(outPath, rendered, "utf-8");
  } else {
    process.stdout.write(rendered);
  }
}

const isDirectRun =
  process.argv[1] && path.resolve(process.argv[1]) === path.resolve(fileURLToPath(import.meta.url));
if (isDirectRun) {
  main();
}
