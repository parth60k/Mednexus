#!/usr/bin/env node
/**
 * Validated Nginx configuration renderer for MEDNEXUS frontend deployments.
 *
 * Reads `frontend/nginx.conf` as the single canonical source template and replaces
 * ONLY the `connect-src 'self';` CSP directive when `VITE_API_BASE_URL` specifies a
 * valid separate API origin:
 *   1. Same-origin deployments (VITE_API_BASE_URL unset or relative e.g. "/api")
 *      -> preserves `connect-src 'self';`
 *   2. Separate-origin deployments (VITE_API_BASE_URL="https://api.example.org/api")
 *      -> replaces with `connect-src 'self' https://api.example.org;`
 *
 * Strictly rejects wildcards, credentials, query/fragment/arbitrary paths,
 * remote plaintext HTTP, literal "undefined"/"null" strings, and injection characters.
 */

import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const SCRIPT_DIR = path.dirname(fileURLToPath(import.meta.url));
export const DEFAULT_TEMPLATE_PATH = path.resolve(SCRIPT_DIR, "../nginx.conf");

const DANGEROUS_CHARS = /[\s;,'"`\\*<>\r\n]/;
const ALLOWED_LOCAL_HTTP_HOSTS = new Set(["localhost", "127.0.0.1"]);
const ALLOWED_API_PATHS = new Set(["", "/", "/api", "/api/"]);

/**
 * Validate an API base URL and extract a single normalized CSP origin, or null for same-origin.
 * Fails closed (throws Error) on invalid, wildcard, credentialed, or malformed values.
 */
export function resolveApiOriginForCsp(rawApiBaseUrl) {
  if (rawApiBaseUrl === undefined || rawApiBaseUrl === null) {
    return null;
  }
  const trimmed = String(rawApiBaseUrl).trim();
  if (!trimmed) {
    return null;
  }
  if (trimmed.toLowerCase() === "undefined" || trimmed.toLowerCase() === "null") {
    throw new Error(
      `Invalid VITE_API_BASE_URL for CSP: literal "${trimmed}" is not a valid API origin.`,
    );
  }
  if (trimmed.startsWith("/")) {
    if (DANGEROUS_CHARS.test(trimmed)) {
      throw new Error(
        `Invalid relative VITE_API_BASE_URL for CSP: disallowed characters ("${trimmed}").`,
      );
    }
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
  if (parsed.protocol === "http:" && !ALLOWED_LOCAL_HTTP_HOSTS.has(parsed.hostname)) {
    throw new Error(
      `Invalid VITE_API_BASE_URL for CSP: plaintext http: is only allowed for localhost/127.0.0.1 (got "${parsed.hostname}").`,
    );
  }
  if (parsed.username || parsed.password) {
    throw new Error("Invalid VITE_API_BASE_URL for CSP: embedded credentials are not allowed.");
  }
  if (!parsed.hostname || parsed.hostname.includes("*")) {
    throw new Error("Invalid VITE_API_BASE_URL for CSP: wildcard or empty hostname is not allowed.");
  }
  if (parsed.search || parsed.hash) {
    throw new Error(
      "Invalid VITE_API_BASE_URL for CSP: query strings and fragments are not allowed.",
    );
  }
  if (!ALLOWED_API_PATHS.has(parsed.pathname)) {
    throw new Error(
      `Invalid VITE_API_BASE_URL for CSP: unsupported path "${parsed.pathname}" (expected origin or /api).`,
    );
  }

  return parsed.origin;
}

/**
 * Render the final Nginx configuration from the canonical `frontend/nginx.conf` template.
 */
export function renderNginxConfig(rawApiBaseUrl, templatePath = DEFAULT_TEMPLATE_PATH) {
  const template = fs.readFileSync(templatePath, "utf-8");

  const cspHeaderMatches = template.match(/add_header\s+Content-Security-Policy\b/g) ?? [];
  if (cspHeaderMatches.length !== 1) {
    throw new Error(
      `Nginx template must contain exactly one Content-Security-Policy header (found ${cspHeaderMatches.length}).`,
    );
  }

  const connectSelfMatches = template.match(/connect-src 'self';/g) ?? [];
  if (connectSelfMatches.length !== 1) {
    throw new Error(
      `Nginx template must contain exactly one "connect-src 'self';" directive (found ${connectSelfMatches.length}).`,
    );
  }

  const apiOrigin = resolveApiOriginForCsp(rawApiBaseUrl);
  if (!apiOrigin) {
    return template;
  }

  return template.replace("connect-src 'self';", `connect-src 'self' ${apiOrigin};`);
}

function main() {
  const args = process.argv.slice(2);
  let apiBaseUrl = process.env.VITE_API_BASE_URL ?? "/api";
  let outPath = null;
  let templatePath = DEFAULT_TEMPLATE_PATH;

  for (let i = 0; i < args.length; i += 1) {
    if (args[i] === "--api-base-url" && i + 1 < args.length) {
      apiBaseUrl = args[i + 1];
      i += 1;
    } else if (args[i] === "--out" && i + 1 < args.length) {
      outPath = args[i + 1];
      i += 1;
    } else if (args[i] === "--template" && i + 1 < args.length) {
      templatePath = path.resolve(args[i + 1]);
      i += 1;
    }
  }

  const rendered = renderNginxConfig(apiBaseUrl, templatePath);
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
