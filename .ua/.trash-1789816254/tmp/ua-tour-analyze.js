const fs = require('fs');

const [inputPath, outputPath] = process.argv.slice(2);
if (!inputPath || !outputPath) {
  console.error('Usage: node ua-tour-analyze.js <input> <output>');
  process.exit(1);
}

try {
  const input = JSON.parse(fs.readFileSync(inputPath, 'utf8'));
  const nodes = input.nodes || [];
  const edges = input.edges || [];
  const layers = input.layers || [];
  const nodeById = new Map(nodes.map(node => [node.id, node]));
  const fanIn = new Map(nodes.map(node => [node.id, 0]));
  const fanOut = new Map(nodes.map(node => [node.id, 0]));
  for (const edge of edges) {
    if (fanOut.has(edge.source)) fanOut.set(edge.source, fanOut.get(edge.source) + 1);
    if (fanIn.has(edge.target)) fanIn.set(edge.target, fanIn.get(edge.target) + 1);
  }

  const rank = (counts, key) => nodes.map(node => ({ id: node.id, [key]: counts.get(node.id), name: node.name }))
    .sort((a, b) => b[key] - a[key] || a.id.localeCompare(b.id)).slice(0, 20);
  const fanInRanking = rank(fanIn, 'fanIn');
  const fanOutRanking = rank(fanOut, 'fanOut');
  const codeNodes = nodes.filter(node => node.type === 'file');
  const sortedIn = [...codeNodes].sort((a, b) => fanIn.get(a.id) - fanIn.get(b.id));
  const lowInCutoff = sortedIn[Math.max(0, Math.ceil(sortedIn.length * 0.25) - 1)]?.id;
  const lowInThreshold = lowInCutoff ? fanIn.get(lowInCutoff) : 0;
  const sortedOut = [...codeNodes].sort((a, b) => fanOut.get(b.id) - fanOut.get(a.id));
  const highOutThreshold = sortedOut[Math.max(0, Math.ceil(sortedOut.length * 0.10) - 1)] ? fanOut.get(sortedOut[Math.max(0, Math.ceil(sortedOut.length * 0.10) - 1)].id) : Infinity;
  const entryNames = new Set(['index.ts','index.js','main.ts','main.js','app.ts','app.js','server.ts','server.js','mod.rs','main.go','main.py','main.rs','manage.py','app.py','wsgi.py','asgi.py','run.py','__main__.py','application.java','program.cs','config.ru','index.php','app.swift','application.kt','main.cpp','main.c']);
  const entryPointCandidates = nodes.map(node => {
    let score = 0;
    const path = String(node.filePath || '');
    const name = String(node.name || '').toLowerCase();
    if (node.type === 'file') {
      if (entryNames.has(name)) score += 3;
      if (path.split(/[\\/]/).length <= 2) score += 1;
      if (fanOut.get(node.id) >= highOutThreshold) score += 1;
      if (fanIn.get(node.id) <= lowInThreshold) score += 1;
    } else if (node.type === 'document') {
      if (path.toLowerCase() === 'readme.md') score += 5;
      else if (/^[^\\/]+\.md$/i.test(path)) score += 2;
    }
    return { id: node.id, score, name: node.name, summary: node.summary };
  }).filter(x => x.score > 0).sort((a, b) => b.score - a.score || a.id.localeCompare(b.id)).slice(0, 5);

  let startNode = entryPointCandidates.find(candidate => nodeById.get(candidate.id)?.type === 'file')?.id;
  if (nodeById.has('file:run_server.py')) startNode = 'file:run_server.py';
  const allowed = new Set(['imports', 'calls']);
  const adjacency = new Map(nodes.map(node => [node.id, []]));
  for (const edge of edges) if (allowed.has(edge.type) && adjacency.has(edge.source) && nodeById.has(edge.target)) adjacency.get(edge.source).push(edge.target);
  for (const targets of adjacency.values()) targets.sort();
  const order = [], depthMap = {}, byDepth = {};
  if (startNode) {
    const queue = [startNode];
    depthMap[startNode] = 0;
    while (queue.length) {
      const id = queue.shift();
      order.push(id);
      const depth = depthMap[id];
      (byDepth[depth] ||= []).push(id);
      for (const target of adjacency.get(id) || []) {
        if (!(target in depthMap)) {
          depthMap[target] = depth + 1;
          queue.push(target);
        }
      }
    }
  }

  const inventory = categoryTypes => nodes.filter(node => categoryTypes.has(node.type)).map(node => ({ id: node.id, name: node.name, type: node.type, summary: node.summary }));
  const nonCodeFiles = {
    documentation: inventory(new Set(['document'])),
    infrastructure: inventory(new Set(['service', 'pipeline', 'resource'])),
    data: inventory(new Set(['table', 'schema', 'endpoint'])),
    config: inventory(new Set(['config']))
  };

  const relation = new Map();
  for (const edge of edges) {
    if (!allowed.has(edge.type)) continue;
    relation.set(`${edge.source}\u0000${edge.target}\u0000${edge.type}`, true);
  }
  const clusters = [];
  const usedKeys = new Set();
  for (const a of nodes) for (const b of nodes) {
    if (a.id >= b.id) continue;
    const bidirectional = [...allowed].some(type => relation.has(`${a.id}\u0000${b.id}\u0000${type}`) && relation.has(`${b.id}\u0000${a.id}\u0000${type}`));
    if (!bidirectional) continue;
    const cluster = new Set([a.id, b.id]);
    let expanded = true;
    while (expanded && cluster.size < 5) {
      expanded = false;
      for (const candidate of nodes) {
        if (cluster.has(candidate.id)) continue;
        const connections = [...cluster].filter(member => edges.some(e => (e.source === candidate.id && e.target === member) || (e.source === member && e.target === candidate.id))).length;
        if (connections >= 2) { cluster.add(candidate.id); expanded = true; if (cluster.size === 5) break; }
      }
    }
    const ids = [...cluster].sort();
    const key = ids.join('|');
    if (usedKeys.has(key)) continue;
    usedKeys.add(key);
    const edgeCount = edges.filter(e => cluster.has(e.source) && cluster.has(e.target)).length;
    clusters.push({ nodes: ids, edgeCount });
  }
  clusters.sort((a, b) => b.edgeCount - a.edgeCount || a.nodes.join().localeCompare(b.nodes.join()));

  const nodeSummaryIndex = Object.fromEntries(nodes.map(node => [node.id, { name: node.name, type: node.type, summary: node.summary }]));
  const output = {
    scriptCompleted: true,
    entryPointCandidates,
    fanInRanking,
    fanOutRanking,
    bfsTraversal: { startNode, order, depthMap, byDepth },
    nonCodeFiles,
    clusters: clusters.slice(0, 10),
    layers: { count: layers.length, list: layers.map(({ id, name, description }) => ({ id, name, description })) },
    nodeSummaryIndex,
    totalNodes: nodes.length,
    totalEdges: edges.length
  };
  fs.writeFileSync(outputPath, JSON.stringify(output, null, 2));
} catch (error) {
  console.error(error.stack || String(error));
  process.exit(1);
}
