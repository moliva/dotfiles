#!/usr/bin/env bun
/**
 * MCP client for the Slack Search workflow: signs in to a Slack MCP server and lists its users and channels.
 *
 *   bun slack-mcp.ts login   open the browser, sign in once, store the tokens
 *   bun slack-mcp.ts sync    print {"users": [...], "channels": [...]} as JSON
 *
 * SLACK_MCP_URL is the MCP server URL. Tokens live in alfred_workflow_data (mcp-auth.json, mode 600).
 * `sync` never opens a browser: it exits 2 when a login is needed and 1 on any other error.
 */
import { randomBytes } from "node:crypto";
import { mkdirSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { dirname, join } from "node:path";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { UnauthorizedError, type OAuthClientProvider } from "@modelcontextprotocol/sdk/client/auth.js";
import { StreamableHTTPClientTransport } from "@modelcontextprotocol/sdk/client/streamableHttp.js";
import type {
  OAuthClientInformationMixed,
  OAuthClientMetadata,
  OAuthTokens,
} from "@modelcontextprotocol/sdk/shared/auth.js";

const EXIT_LOGIN = 2;
const LOGIN_TIMEOUT_MS = 180_000;
const SYNC_TIMEOUT_MS = 60_000;
const PAGE_LIMIT = 200;
const MAX_PAGES = 50;

const DATA_DIR =
  process.env.alfred_workflow_data ||
  join(homedir(), "Library/Application Support/Alfred/Workflow Data/com.moliva.slack-search");
const AUTH_FILE = join(DATA_DIR, "mcp-auth.json");

type Store = {
  clientInformation?: OAuthClientInformationMixed;
  tokens?: OAuthTokens;
  codeVerifier?: string;
};

export class LoginRequired extends Error {}

export function readStore(file: string): Store {
  try {
    return JSON.parse(readFileSync(file, "utf8"));
  } catch {
    return {};
  }
}

export function writeStore(file: string, store: Store): void {
  mkdirSync(dirname(file), { recursive: true, mode: 0o700 });
  const tmp = `${file}.${process.pid}.tmp`;
  writeFileSync(tmp, JSON.stringify(store), { mode: 0o600 });
  renameSync(tmp, file);
}

/** Keeps the OAuth client registration, tokens and PKCE verifier in one private file. */
export class FileProvider implements OAuthClientProvider {
  private expectedState = "";

  constructor(
    private readonly file: string,
    private readonly redirect: string,
    private readonly interactive: boolean,
  ) {}

  get redirectUrl(): string {
    return this.redirect;
  }

  get clientMetadata(): OAuthClientMetadata {
    return {
      client_name: "Alfred Slack Search",
      redirect_uris: [this.redirect],
      grant_types: ["authorization_code", "refresh_token"],
      response_types: ["code"],
      token_endpoint_auth_method: "none",
    };
  }

  /** The state sent with the authorization request, for the callback to check. */
  get lastState(): string {
    return this.expectedState;
  }

  state(): string {
    this.expectedState = randomBytes(16).toString("hex");
    return this.expectedState;
  }

  clientInformation(): OAuthClientInformationMixed | undefined {
    return readStore(this.file).clientInformation;
  }

  saveClientInformation(clientInformation: OAuthClientInformationMixed): void {
    writeStore(this.file, { ...readStore(this.file), clientInformation });
  }

  tokens(): OAuthTokens | undefined {
    return readStore(this.file).tokens;
  }

  saveTokens(tokens: OAuthTokens): void {
    writeStore(this.file, { ...readStore(this.file), tokens });
  }

  saveCodeVerifier(codeVerifier: string): void {
    writeStore(this.file, { ...readStore(this.file), codeVerifier });
  }

  codeVerifier(): string {
    const verifier = readStore(this.file).codeVerifier;
    if (!verifier) throw new Error("no PKCE code verifier saved");
    return verifier;
  }

  redirectToAuthorization(authorizationUrl: URL): void {
    if (!this.interactive) throw new LoginRequired("login required");
    Bun.spawn(["open", authorizationUrl.toString()]);
  }

  invalidateCredentials(scope: "all" | "client" | "tokens" | "verifier" | "discovery"): void {
    const store = readStore(this.file);
    if (scope === "all") return writeStore(this.file, {});
    if (scope === "client") delete store.clientInformation;
    if (scope === "tokens") delete store.tokens;
    if (scope === "verifier") delete store.codeVerifier;
    writeStore(this.file, store);
  }
}

/** The JSON a tool returned as text; throws the tool's own message when it reports an error. */
export function toolJson(result: object): any {
  const { content, isError } = result as { content?: unknown; isError?: boolean };
  const parts = Array.isArray(content) ? content : [];
  const text = parts
    .filter((part: any) => part?.type === "text")
    .map((part: any) => part.text)
    .join("");
  if (isError) throw new Error(text.slice(0, 200) || "the tool reported an error");
  try {
    return JSON.parse(text);
  } catch {
    throw new Error(`unexpected tool output: ${text.slice(0, 120)}`);
  }
}

/** Follows next_cursor until the server stops returning one. */
export async function pageAll(
  call: (args: Record<string, unknown>) => Promise<any>,
  base: Record<string, unknown>,
  key: string,
): Promise<unknown[]> {
  const rows: unknown[] = [];
  let cursor: string | undefined;
  for (let page = 0; page < MAX_PAGES; page++) {
    const data = await call(cursor ? { ...base, cursor } : base);
    rows.push(...(data?.[key] ?? []));
    cursor = data?.next_cursor || undefined;
    if (!cursor) break;
  }
  return rows;
}

export async function fetchDirectory(call: (tool: "list_users" | "list_channels", args: Record<string, unknown>) => Promise<any>) {
  const users = await pageAll((args) => call("list_users", args), { limit: PAGE_LIMIT }, "users");
  const channels = (types: string) =>
    pageAll((args) => call("list_channels", args), { limit: PAGE_LIMIT, types, exclude_archived: true }, "channels");
  try {
    return { users, channels: await channels("public_channel,private_channel") };
  } catch (error) {
    // servers whose Slack app can't read private channels answer missing_scope; public ones still work
    if (!String((error as Error)?.message).includes("missing_scope")) throw error;
    return { users, channels: await channels("public_channel") };
  }
}

function withTimeout<T>(promise: Promise<T>, ms: number, message: string): Promise<T> {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error(message)), ms);
    promise.then(
      (value) => {
        clearTimeout(timer);
        resolve(value);
      },
      (error) => {
        clearTimeout(timer);
        reject(error);
      },
    );
  });
}

function newClient(url: string, provider: FileProvider) {
  const transport = new StreamableHTTPClientTransport(new URL(url), { authProvider: provider });
  const client = new Client({ name: "alfred-slack-search", version: "1.0.0" });
  return { client, transport };
}

async function toolNames(client: Client): Promise<Record<"list_users" | "list_channels", string>> {
  const { tools } = await client.listTools();
  const find = (wanted: string) => {
    const tool =
      tools.find((t) => t.name === wanted) ?? tools.find((t) => t.name.endsWith(`__${wanted}`) || t.name.endsWith(`_${wanted}`));
    if (!tool) throw new Error(`the server has no ${wanted} tool`);
    return tool.name;
  };
  return { list_users: find("list_users"), list_channels: find("list_channels") };
}

async function sync(url: string): Promise<string> {
  const provider = new FileProvider(AUTH_FILE, "http://127.0.0.1/callback", false);
  const { client, transport } = newClient(url, provider);
  try {
    await client.connect(transport);
  } catch (error) {
    if (error instanceof LoginRequired || error instanceof UnauthorizedError) throw new LoginRequired("login required");
    throw error;
  }
  try {
    const names = await toolNames(client);
    const directory = await fetchDirectory(async (tool, args) =>
      toolJson(await client.callTool({ name: names[tool], arguments: args })),
    );
    return JSON.stringify(directory);
  } finally {
    await client.close().catch(() => {});
  }
}

async function login(url: string): Promise<string> {
  writeStore(AUTH_FILE, {});

  let resolveCode!: (code: string) => void;
  let rejectCode!: (error: Error) => void;
  const code = new Promise<string>((resolve, reject) => {
    resolveCode = resolve;
    rejectCode = reject;
  });
  let provider!: FileProvider;

  // the redirect URL needs the port, so the provider is created once the server is listening
  const server = Bun.serve({
    hostname: "127.0.0.1",
    port: 0,
    fetch(request) {
      const callback = new URL(request.url);
      if (callback.pathname !== "/callback") return new Response("Not found", { status: 404 });
      const want = provider.lastState;
      const authCode = callback.searchParams.get("code");
      const failure = callback.searchParams.get("error");
      if (failure || !authCode || (want && callback.searchParams.get("state") !== want)) {
        rejectCode(new Error(failure ? `sign-in failed: ${failure}` : "sign-in callback was not valid"));
        return new Response("Sign-in failed. Close this tab and try again.", { status: 400 });
      }
      resolveCode(authCode);
      return new Response("Signed in to Slack Search. You can close this tab.");
    },
  });
  const redirect = `http://127.0.0.1:${server.port}/callback`;
  provider = new FileProvider(AUTH_FILE, redirect, true);

  try {
    const { client, transport } = newClient(url, provider);
    try {
      await client.connect(transport);
      await client.close().catch(() => {});
    } catch (error) {
      if (!(error instanceof UnauthorizedError)) throw error;
      console.error("Waiting for the browser sign-in…");
      await transport.finishAuth(await withTimeout(code, LOGIN_TIMEOUT_MS, "timed out waiting for the browser sign-in"));
    }

    // a fresh connection proves the stored tokens work
    const verify = newClient(url, new FileProvider(AUTH_FILE, redirect, false));
    await verify.client.connect(verify.transport);
    const names = await toolNames(verify.client);
    await verify.client.close().catch(() => {});
    return `signed in (${Object.keys(names).length} tools found)`;
  } finally {
    server.stop(true);
  }
}

async function main(): Promise<void> {
  const command = process.argv[2];
  const url = process.env.SLACK_MCP_URL?.trim();
  if (command !== "login" && command !== "sync") {
    console.error("usage: slack-mcp.ts login|sync");
    process.exit(1);
  }
  if (!url) {
    console.error("SLACK_MCP_URL is not set");
    process.exit(1);
  }
  const timer = setTimeout(
    () => {
      console.error("timed out");
      process.exit(1);
    },
    command === "login" ? LOGIN_TIMEOUT_MS + SYNC_TIMEOUT_MS : SYNC_TIMEOUT_MS,
  );
  try {
    const output = await (command === "login" ? login(url) : sync(url));
    await Bun.write(Bun.stdout, output + "\n");
    clearTimeout(timer);
    process.exit(0);
  } catch (error) {
    if (error instanceof LoginRequired) {
      console.error("login required");
      process.exit(EXIT_LOGIN);
    }
    console.error(error instanceof Error ? error.message : String(error));
    process.exit(1);
  }
}

if (import.meta.main) await main();
