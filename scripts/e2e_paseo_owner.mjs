// Owner actions on a local Paseo daemon, for scripts/e2e.py.
// Usage: node e2e_paseo_owner.mjs <host:port> approval-code <permission>...
//        node e2e_paseo_owner.mjs <host:port> revoke <label>
const clientModule =
  process.env.PASEO_CLIENT ?? "/opt/paseo/packages/client/dist/node/index.js";
const { createHostClient } = await import(clientModule);

const [host, command, ...args] = process.argv.slice(2);
const client = createHostClient(host, { clientId: "ha-paseo-e2e", clientType: "cli" });
await client.connect();

if (command === "approval-code") {
  console.log(JSON.stringify(await client.createMcpServerApprovalCode(args)));
} else if (command === "revoke") {
  const { credentials } = await client.listMcpServerAccess();
  const revoked = [];
  for (const credential of credentials.filter((c) => c.label === args[0])) {
    if (await client.revokeMcpServerCredential(credential.id)) revoked.push(credential.id);
  }
  console.log(JSON.stringify({ revoked: revoked.length }));
} else {
  throw new Error(`Unknown command: ${command}`);
}
process.exit(0);
