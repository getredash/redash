import crypto from "crypto";
import http from "http";
import type { AddressInfo } from "net";
import { OAUTH_CLIENT_ID } from "./env";

export interface Tokens {
  access_token: string;
  refresh_token: string;
  scope: string;
  expires_in: number;
}

/** What Redash sent the browser back to the application with. */
export type Redirect = Record<string, string>;

export interface Reply {
  status: number;
  /** The `WWW-Authenticate` header, which says what's wrong with the token or which scope is missing. */
  challenge: string;
  body: any;
}

/** One attempt to connect: the page to open in the browser, and what's needed to finish afterwards. */
export interface Attempt {
  url: string;
  state: string;
  verifier: string;
  redirect: Promise<Redirect>;
}

/**
 * A sample application that connects to Redash with OAuth, the way a command line tool does: it only knows the
 * address of Redash, finds the rest from its metadata, sends the user to the browser, and gets the answer on a
 * local port. Doesn't use the browser's session or an API key.
 */
export class SampleOAuthClient {
  tokens: Tokens | null = null;
  metadata: Record<string, any> = {};
  redirectUri = "";
  private server = http.createServer((request, response) => this.receive(request, response));
  private onRedirect: ((redirect: Redirect) => void) | null = null;

  private constructor(
    readonly address: string,
    readonly clientId: string
  ) {}

  static async start(address: string, clientId = OAUTH_CLIENT_ID): Promise<SampleOAuthClient> {
    const client = new SampleOAuthClient(address.replace(/\/$/, ""), clientId);
    // As the API says: a request without a valid token points to the metadata
    const { status, challenge } = await client.request("GET", "/api/users/me", { token: "redash_oat_none" });
    const resourceMetadataUrl = /resource_metadata="([^"]+)"/.exec(challenge)?.[1];
    if (status !== 401 || !resourceMetadataUrl) {
      throw new Error(`Redash didn't say where its metadata is (${status} ${challenge}). Is REDASH_HOST set?`);
    }
    const resource = await (await fetch(resourceMetadataUrl)).json();
    const issuer = new URL(resource.authorization_servers[0]);
    const path = issuer.pathname.replace(/\/$/, "");
    client.metadata = await (await fetch(`${issuer.origin}/.well-known/oauth-authorization-server${path}`)).json();

    await new Promise<void>((resolve) => client.server.listen(0, "localhost", resolve));
    client.redirectUri = `http://localhost:${(client.server.address() as AddressInfo).port}/callback`;
    return client;
  }

  async stop() {
    this.server.closeAllConnections();
    await new Promise((resolve) => this.server.close(resolve));
  }

  /** Starts connecting. The user has to open `url` and approve; `overrides` change the request. */
  connect(scope: string, overrides: Record<string, string> = {}): Attempt {
    const verifier = crypto.randomBytes(32).toString("base64url");
    const state = crypto.randomBytes(16).toString("base64url");
    const params = new URLSearchParams({
      response_type: "code",
      client_id: this.clientId,
      redirect_uri: this.redirectUri,
      scope,
      state,
      code_challenge: crypto.createHash("sha256").update(verifier).digest("base64url"),
      code_challenge_method: "S256",
      ...overrides,
    });
    const redirect = new Promise<Redirect>((resolve, reject) => {
      this.onRedirect = (answer) =>
        answer.state === state ? resolve(answer) : reject(new Error("The answer is for another attempt to connect."));
    });
    return { url: `${this.metadata.authorization_endpoint}?${params}`, state, verifier, redirect };
  }

  /** Exchanges the code for tokens, and keeps them when it works. */
  async redeem(code: string, verifier: string): Promise<Reply> {
    return this.requestTokens({
      grant_type: "authorization_code",
      code,
      redirect_uri: this.redirectUri,
      code_verifier: verifier,
    });
  }

  async refresh(refreshToken = this.tokens?.refresh_token || ""): Promise<Reply> {
    return this.requestTokens({ grant_type: "refresh_token", refresh_token: refreshToken });
  }

  async revoke(token: string): Promise<number> {
    const body = new URLSearchParams({ client_id: this.clientId, token });
    return (await fetch(this.metadata.revocation_endpoint, { method: "POST", body })).status;
  }

  /** Calls the Redash API with the access token. */
  async request(method: string, path: string, options: { data?: unknown; token?: string } = {}): Promise<Reply> {
    const response = await fetch(this.address + path, {
      method,
      headers: {
        Authorization: `Bearer ${options.token ?? this.tokens?.access_token}`,
        ...(options.data === undefined ? {} : { "Content-Type": "application/json" }),
      },
      body: options.data === undefined ? undefined : JSON.stringify(options.data),
      redirect: "manual",
    });
    return toReply(response);
  }

  /** Runs a query and returns its result. Takes both the "execute" and "read" scopes. */
  async runQuery(dataSourceId: number, query: string): Promise<{ columns: any[]; rows: any[] }> {
    const data = { data_source_id: dataSourceId, query, max_age: 0, parameters: {} };
    let { job } = (await this.request("POST", "/api/query_results", { data })).body;
    const deadline = Date.now() + 60_000;
    while (job.status < 3) {
      if (Date.now() > deadline) {
        throw new Error("The query did not finish in time - is a Redash worker running?");
      }
      await new Promise((resolve) => setTimeout(resolve, 300));
      job = (await this.request("GET", `/api/jobs/${job.id}`)).body.job;
    }
    if (job.status !== 3) {
      throw new Error(`The query failed: ${job.error}`);
    }
    return (await this.request("GET", `/api/query_results/${job.query_result_id}`)).body.query_result.data;
  }

  private async requestTokens(params: Record<string, string>): Promise<Reply> {
    const body = new URLSearchParams({ client_id: this.clientId, ...params });
    const reply = await toReply(await fetch(this.metadata.token_endpoint, { method: "POST", body }));
    if (reply.status === 200) {
      this.tokens = reply.body;
    }
    return reply;
  }

  private receive(request: http.IncomingMessage, response: http.ServerResponse) {
    const url = new URL(request.url || "/", this.redirectUri);
    if (url.pathname === "/callback") {
      this.onRedirect?.(Object.fromEntries(url.searchParams));
    }
    response.setHeader("Content-Type", "text/html");
    response.end("<p>You can close this window and return to the sample application.</p>");
  }
}

async function toReply(response: Response): Promise<Reply> {
  const text = await response.text();
  let body: any = text;
  try {
    body = JSON.parse(text);
  } catch {
    // Not every error is JSON
  }
  return { status: response.status, challenge: response.headers.get("WWW-Authenticate") || "", body };
}
