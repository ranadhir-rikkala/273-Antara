import assert from "node:assert/strict";
import { describe, test } from "node:test";
import { mcpSetup } from "./mcp.ts";

const ORIGIN = "https://antara.example";
const BOB = { user: "bob", groups: ["contractors", "employees"] };

describe("connecting an AI assistant over MCP", () => {
  test("the endpoint is this site's /mcp", () => {
    assert.equal(mcpSetup("headers", ORIGIN, BOB).url, "https://antara.example/mcp");
    assert.equal(mcpSetup("headers", `${ORIGIN}/`, BOB).url, "https://antara.example/mcp");
  });

  test("header sign-in names the person in the same headers the web app sends", () => {
    const setup = mcpSetup("headers", ORIGIN, BOB);
    assert.deepEqual(setup.headers, [
      ["X-User-Id", "bob"],
      ["X-User-Groups", "contractors,employees"],
    ]);
    assert.equal(
      setup.claudeCode,
      'claude mcp add --transport http antara https://antara.example/mcp --header "X-User-Id: bob" --header "X-User-Groups: contractors,employees"',
    );
    assert.match(setup.credentials, /No token is needed/);
  });

  test("Claude Desktop bridges to the endpoint with mcp-remote and the same headers", () => {
    const config = JSON.parse(mcpSetup("headers", ORIGIN, BOB).desktop);
    assert.deepEqual(config, {
      mcpServers: {
        antara: {
          command: "npx",
          args: ["-y", "mcp-remote", "https://antara.example/mcp", "--header", "X-User-Id:bob", "--header", "X-User-Groups:contractors,employees"],
        },
      },
    });
  });

  test("password sign-in needs the service token, because the session cookie stays in the browser", () => {
    const setup = mcpSetup("password", ORIGIN, BOB);
    assert.deepEqual(setup.headers, [
      ["Authorization", "Bearer <service token>"],
      ["X-User-Id", "bob"],
      ["X-User-Groups", "contractors,employees"],
    ]);
    assert.match(setup.credentials, /service token/);
  });

  test("company sign-in sends an access token", () => {
    const setup = mcpSetup("oidc", ORIGIN, BOB);
    assert.deepEqual(setup.headers, [["Authorization", "Bearer <access token>"]]);
    assert.match(setup.credentials, /access token/);
  });

  test("tools act as the signed-in person", () => {
    assert.match(mcpSetup("headers", ORIGIN, BOB).actsAs, /^Tools act as bob/);
  });
});
