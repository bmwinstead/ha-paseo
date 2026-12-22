# ha-paseo

A Home Assistant integration for [Paseo](https://paseo.sh). This version signs Home Assistant in to the MCP server of a Paseo daemon and tests the connection. It does not have entities or actions yet.

## Before you start

- Use Home Assistant 2026.12 or later.
- Use Paseo 0.22.3 or later. In the MCP server settings of Paseo, turn on the MCP server and sign-in.
- Paseo answers sign-in requests only on addresses that it knows: its public URL and its listen address. To use a different address, add it as a custom URL in the MCP server settings of Paseo.
- After sign-in, Paseo sends your browser back to Home Assistant. Paseo accepts only an https return address, or http on `localhost`, `127.0.0.1`, or `[::1]`. So open Home Assistant through its https address, or turn on My Home Assistant.

## Add the repository to HACS

1. In Home Assistant, open **HACS**.
2. Open the menu in the top-right corner, then select **Custom repositories**.
3. In **Repository**, enter `https://github.com/bmwinstead/ha-paseo`.
4. In **Type**, select **Integration**, then select **Add**.
5. Search for **Paseo**, open it, then select **Download**.
6. Restart Home Assistant.

## Sign in to Paseo

1. Go to **Settings** > **Devices & services**, select **Add integration**, then select **Paseo**.
2. Enter the base address of your Paseo daemon, for example `https://paseo.example.com`. Do not add `/mcp`. Home Assistant adds it.
3. Select **Submit**. Home Assistant opens the Paseo sign-in page.
4. Approve the sign-in in the Paseo app. If you cannot reach the app, select **Enter an approval code** and type a code that you made in the Paseo app.
5. Give Home Assistant the permissions `workspace.read`, `workspace.write`, and `workspace.manage`. The connection test needs `workspace.read`. Later versions of this integration need the other two to start agents.

Paseo then sends you back to Home Assistant. Home Assistant calls the `list_agents` tool with the new token. If the call works, Home Assistant adds the Paseo entry.

## Sign in again

Paseo tokens do not expire. If you revoke the token in Paseo, the Paseo entry fails to load. Home Assistant then asks you to sign in again in **Settings** > **Devices & services**. Open that request and do steps 3 to 5 of the sign-in again.

## Remove the integration

When you delete the Paseo entry, Home Assistant deletes its copy of the token. The token stays valid in Paseo. To revoke it, delete the **Home Assistant** sign-in in the MCP server settings of Paseo.

## Errors

| Error | Cause | Fix |
| --- | --- | --- |
| Paseo does not accept *address* as the sign-in return address | You opened Home Assistant through a plain http address on your network. | Open Home Assistant through its https address, or turn on My Home Assistant. |
| Cannot connect to Paseo | The address is wrong, sign-in is off, or Paseo does not know the address. | Check the address and the MCP server settings of Paseo. |
| The connection test with list_agents failed | The sign-in did not give `workspace.read`. | Sign in again and give `workspace.read`. |

## Development

To run the tests, use Python 3.14:

```sh
pip install -r requirements_test.txt
pytest
```

`scripts/e2e.py` runs the config flow of a real Home Assistant against a real, temporary Paseo daemon. It needs the `paseo` CLI and Node.js with the Paseo client. Set `PASEO_CLIENT` if the client is not in `/opt/paseo`. The script uses ports 47613 and 47614 on `127.0.0.1` and temporary folders.

```sh
python scripts/e2e.py
```
