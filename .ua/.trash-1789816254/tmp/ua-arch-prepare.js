const fs = require('fs');

const sourcePath = process.argv[2];
const outputPath = process.argv[3];
const allowedTypes = new Set([
  'file', 'config', 'document', 'service', 'pipeline',
  'table', 'schema', 'resource', 'endpoint'
]);

try {
  const graph = JSON.parse(fs.readFileSync(sourcePath, 'utf8'));
  const fileNodes = (graph.nodes || []).filter((node) => allowedTypes.has(node.type));
  const ids = new Set(fileNodes.map((node) => node.id));
  const allEdges = (graph.edges || []).filter(
    (edge) => ids.has(edge.source) && ids.has(edge.target)
  );
  const importEdges = allEdges.filter((edge) => edge.type === 'imports');
  fs.writeFileSync(outputPath, JSON.stringify({ fileNodes, importEdges, allEdges }, null, 2));
} catch (error) {
  console.error(error.stack || String(error));
  process.exit(1);
}
