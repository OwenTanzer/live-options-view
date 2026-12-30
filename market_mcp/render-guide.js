'use strict';
// Run from the repository root with node market_mcp/render-guide.js > market_mcp/GUIDE.md
const { Protocol, VERSION } = require('./server');

async function render() {
  const protocol = new Protocol(null);
  const call = (method, params) => protocol.handle({jsonrpc:'2.0',id:1,method,params});
  await call('initialize',{protocolVersion:VERSION,clientInfo:{name:'docs',version:'1'},capabilities:{}});
  await protocol.handle({jsonrpc:'2.0',method:'notifications/initialized'});
  const {result:{tools}} = await call('tools/list',{});
  const {result:{structuredContent:page}} = await call('tools/call',{name:'market_tools_guide',arguments:{}});
  const lines = [
    '# Market tools guide', '',
    'Generated from the local MCP registry with `node market_mcp/render-guide.js`. Check the connected server for its own version.', '',
    '`'+page.schema+'` · '+page.serverInfo.name+' '+page.serverInfo.version+' · MCP '+page.protocolVersion, '',
    'Interface SHA-256 `'+page.interface_sha256+'`', ''
  ];
  for (const [heading, text] of Object.entries(page.sections)) {
    lines.push('**'+heading[0].toUpperCase()+heading.slice(1)+'**', '', text, '');
  }
  lines.push('## Tool arguments', '', '| Tool | Example arguments |', '| --- | --- |');
  for (const [tool, args] of Object.entries(page.examples)) lines.push('| `'+tool+'` | `'+JSON.stringify(args)+'` |');
  lines.push('', '## Inventory in this build', '');
  for (const tool of tools) lines.push('### `'+tool.name+'`', '', tool.description, '');
  return lines.join('\n');
}
if (require.main === module) render().then(text=>process.stdout.write(text));
module.exports = {render};
