const fs = require('fs');
const path = require('path');

const inputPath = process.argv[2];
const outputPath = process.argv[3];

const patternMap = new Map([
  ['routes', 'api'], ['api', 'api'], ['controllers', 'api'], ['endpoints', 'api'], ['handlers', 'api'],
  ['services', 'service'], ['core', 'service'], ['lib', 'service'], ['domain', 'service'], ['logic', 'service'],
  ['models', 'data'], ['db', 'data'], ['data', 'data'], ['persistence', 'data'], ['repository', 'data'], ['entities', 'data'],
  ['components', 'ui'], ['views', 'ui'], ['pages', 'ui'], ['ui', 'ui'], ['layouts', 'ui'], ['screens', 'ui'],
  ['middleware', 'middleware'], ['plugins', 'middleware'], ['interceptors', 'middleware'], ['guards', 'middleware'],
  ['utils', 'utility'], ['helpers', 'utility'], ['common', 'utility'], ['shared', 'utility'], ['tools', 'utility'],
  ['config', 'config'], ['constants', 'config'], ['env', 'config'], ['settings', 'config'],
  ['__tests__', 'test'], ['test', 'test'], ['tests', 'test'], ['spec', 'test'], ['specs', 'test'],
  ['types', 'types'], ['interfaces', 'types'], ['schemas', 'types'], ['contracts', 'types'], ['dtos', 'types'],
  ['hooks', 'hooks'], ['store', 'state'], ['state', 'state'], ['reducers', 'state'], ['actions', 'state'], ['slices', 'state'],
  ['assets', 'assets'], ['static', 'assets'], ['public', 'assets'], ['migrations', 'data'],
  ['docs', 'documentation'], ['documentation', 'documentation'], ['wiki', 'documentation'],
  ['deploy', 'infrastructure'], ['deployment', 'infrastructure'], ['infra', 'infrastructure'], ['infrastructure', 'infrastructure'],
  ['.github', 'ci-cd'], ['.gitlab', 'ci-cd'], ['.circleci', 'ci-cd'], ['docker', 'infrastructure'],
  ['sql', 'data'], ['database', 'data'], ['schema', 'data']
]);

function commonDirectoryPrefix(paths) {
  if (!paths.length) return [];
  const dirs = paths.map((p) => p.replace(/\\/g, '/').split('/').slice(0, -1));
  const prefix = [];
  for (let i = 0; i < Math.min(...dirs.map((d) => d.length)); i++) {
    if (dirs.every((d) => d[i] === dirs[0][i])) prefix.push(dirs[0][i]);
    else break;
  }
  return prefix;
}

function groupName(filePath, prefix, flat) {
  const parts = filePath.replace(/\\/g, '/').split('/');
  const remainder = parts.slice(prefix.length);
  if (!flat && remainder.length > 1) return remainder[0];
  if (!flat && prefix.length === 0 && parts.length === 1) return 'root';
  const name = parts[parts.length - 1].toLowerCase();
  if (/\.(test|spec)\./.test(name) || /^test_.*\.py$/.test(name)) return 'test';
  if (/(^|\.)config\./.test(name) || ['package.json', 'pyproject.toml', 'requirements.txt'].includes(name)) return 'config';
  const ext = path.extname(name).slice(1);
  return ext ? `ext-${ext}` : 'root';
}

function filePattern(filePath) {
  const p = filePath.replace(/\\/g, '/').toLowerCase();
  const base = p.split('/').pop();
  if (/\.(test|spec)\./.test(base) || /^test_.*\.py$/.test(base) || /_test\.go$/.test(base)) return 'test';
  if (base.endsWith('.d.ts')) return 'types';
  if (['dockerfile', 'makefile'].includes(base) || base.startsWith('docker-compose.')) return 'infrastructure';
  if (p.startsWith('.github/workflows/') || ['.gitlab-ci.yml', 'jenkinsfile'].includes(base)) return 'ci-cd';
  if (base.endsWith('.sql')) return 'data';
  if (/\.(graphql|gql|proto)$/.test(base)) return 'types';
  if (/\.(md|rst)$/.test(base)) return 'documentation';
  if (['cargo.toml', 'go.mod', 'gemfile', 'pom.xml', 'build.gradle', 'composer.json'].includes(base)) return 'config';
  if (['index.ts', 'index.js', '__init__.py', 'manage.py', 'config.ru'].includes(base)) return 'entry';
  if (['wsgi.py', 'asgi.py'].includes(base)) return 'config';
  return null;
}

try {
  const input = JSON.parse(fs.readFileSync(inputPath, 'utf8'));
  const nodes = input.fileNodes || [];
  const ids = new Set(nodes.map((n) => n.id));
  const importEdges = (input.importEdges || []).filter((e) => ids.has(e.source) && ids.has(e.target));
  const allEdges = (input.allEdges || []).filter((e) => ids.has(e.source) && ids.has(e.target));
  const paths = nodes.map((n) => n.filePath || n.name || n.id);
  const prefix = commonDirectoryPrefix(paths);
  const dirDepths = paths.map((p) => p.replace(/\\/g, '/').split('/').length - prefix.length);
  const flat = dirDepths.every((depth) => depth <= 1);
  const directoryGroups = {};
  const nodeGroup = new Map();
  for (const node of nodes) {
    const group = groupName(node.filePath || node.name || node.id, prefix, flat);
    (directoryGroups[group] ||= []).push(node.id);
    nodeGroup.set(node.id, group);
  }
  const nodeTypeGroups = {};
  for (const node of nodes) (nodeTypeGroups[node.type] ||= []).push(node.id);
  const fanIn = Object.fromEntries(nodes.map((n) => [n.id, 0]));
  const fanOut = Object.fromEntries(nodes.map((n) => [n.id, 0]));
  const inter = new Map();
  const internal = Object.fromEntries(Object.keys(directoryGroups).map((g) => [g, 0]));
  const involved = Object.fromEntries(Object.keys(directoryGroups).map((g) => [g, 0]));
  for (const edge of importEdges) {
    fanOut[edge.source]++; fanIn[edge.target]++;
    const from = nodeGroup.get(edge.source), to = nodeGroup.get(edge.target);
    involved[from]++; if (to !== from) involved[to]++;
    if (from === to) internal[from]++;
    else inter.set(`${from}\u0000${to}`, (inter.get(`${from}\u0000${to}`) || 0) + 1);
  }
  const interGroupImports = [...inter].map(([key, count]) => {
    const [from, to] = key.split('\u0000'); return { from, to, count };
  });
  const intraGroupDensity = Object.fromEntries(Object.keys(directoryGroups).map((group) => [group, {
    internalEdges: internal[group], totalEdges: involved[group], density: involved[group] ? internal[group] / involved[group] : 0
  }]));
  const patternMatches = {};
  for (const group of Object.keys(directoryGroups)) {
    patternMatches[group] = patternMap.get(group.toLowerCase()) || null;
  }
  const crossCounts = new Map();
  const nodeType = new Map(nodes.map((n) => [n.id, n.type]));
  for (const edge of allEdges) {
    const key = `${nodeType.get(edge.source)}\u0000${nodeType.get(edge.target)}\u0000${edge.type}`;
    crossCounts.set(key, (crossCounts.get(key) || 0) + 1);
  }
  const crossCategoryEdges = [...crossCounts].map(([key, count]) => {
    const [fromType, toType, edgeType] = key.split('\u0000'); return { fromType, toType, edgeType, count };
  });
  const filePaths = paths.map((p) => p.replace(/\\/g, '/'));
  const infraFiles = filePaths.filter((p) => {
    const low = p.toLowerCase(); return /(^|\/)dockerfile/.test(low) || /docker-compose/.test(low) || /(^|\/)(k8s|kubernetes|helm|charts|terraform)(\/|$)/.test(low) || low.startsWith('.github/workflows/') || low === '.gitlab-ci.yml' || low.endsWith('/jenkinsfile');
  });
  const deploymentTopology = {
    hasDockerfile: filePaths.some((p) => /(^|\/)dockerfile/i.test(p)),
    hasCompose: filePaths.some((p) => /docker-compose/i.test(p)),
    hasK8s: filePaths.some((p) => /(^|\/)(k8s|kubernetes|helm|charts)(\/|$)/i.test(p)),
    hasTerraform: filePaths.some((p) => /\.tf(vars)?$/i.test(p) || /(^|\/)terraform(\/|$)/i.test(p)),
    hasCI: filePaths.some((p) => p.startsWith('.github/workflows/') || /\.gitlab-ci\.yml$/i.test(p) || /jenkinsfile$/i.test(p)), infraFiles
  };
  const dataPipeline = {
    schemaFiles: filePaths.filter((p) => /\.(sql|graphql|gql|proto|prisma)$/i.test(p) || /(^|\/)schema(s)?(\/|\.)/i.test(p)),
    migrationFiles: filePaths.filter((p) => /(^|\/)migrations?(\/|$)/i.test(p)),
    dataModelFiles: nodes.filter((n) => /data-model|model|simulation-data/.test((n.tags || []).join(' ').toLowerCase()) || /(^|\/)(models?|data)(\/|$)/i.test(n.filePath || '')).map((n) => n.filePath),
    apiHandlerFiles: nodes.filter((n) => /(api-handler|routing|endpoint)/.test((n.tags || []).join(' ').toLowerCase()) || /(^|\/)(api|routes|controllers)(\/|$)/i.test(n.filePath || '')).map((n) => n.filePath)
  };
  const groups = Object.keys(directoryGroups);
  const documented = new Set();
  for (const node of nodes.filter((n) => n.type === 'document' || /\.(md|rst)$/i.test(n.filePath || ''))) {
    const own = nodeGroup.get(node.id); if (own) documented.add(own);
    const hay = `${node.summary || ''} ${(node.tags || []).join(' ')}`.toLowerCase();
    for (const group of groups) if (hay.includes(group.toLowerCase())) documented.add(group);
  }
  const docCoverage = { groupsWithDocs: documented.size, totalGroups: groups.length, coverageRatio: groups.length ? documented.size / groups.length : 0, undocumentedGroups: groups.filter((g) => !documented.has(g)) };
  const dependencyDirection = [];
  const pairs = new Set(interGroupImports.map((x) => [x.from, x.to].sort().join('\u0000')));
  for (const pair of pairs) {
    const [a, b] = pair.split('\u0000');
    const ab = inter.get(`${a}\u0000${b}`) || 0, ba = inter.get(`${b}\u0000${a}`) || 0;
    if (ab > ba) dependencyDirection.push({ dependent: a, dependsOn: b });
    else if (ba > ab) dependencyDirection.push({ dependent: b, dependsOn: a });
  }
  const result = {
    scriptCompleted: true, commonPathPrefix: prefix.join('/'), directoryGroups, nodeTypeGroups,
    crossCategoryEdges, interGroupImports, intraGroupDensity, patternMatches,
    filePatternMatches: Object.fromEntries(nodes.map((n) => [n.id, filePattern(n.filePath || n.name || '')]).filter(([,v]) => v)),
    deploymentTopology, dataPipeline, docCoverage, dependencyDirection,
    fileStats: { totalFileNodes: nodes.length, filesPerGroup: Object.fromEntries(groups.map((g) => [g, directoryGroups[g].length])), nodeTypeCounts: Object.fromEntries(Object.entries(nodeTypeGroups).map(([k,v]) => [k,v.length])) },
    fileFanIn: fanIn, fileFanOut: fanOut
  };
  fs.writeFileSync(outputPath, JSON.stringify(result, null, 2));
} catch (error) {
  console.error(error.stack || String(error));
  process.exit(1);
}
