from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch
from reportlab.platypus import (
    SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, PageBreak,
    KeepTogether, Flowable, HRFlowable
)
from reportlab.pdfbase.pdfmetrics import stringWidth


OUT = "output/pdf/codebase-interview-study-guide.pdf"
PAGE_W, PAGE_H = A4
MARGIN = 42


styles = getSampleStyleSheet()
styles.add(ParagraphStyle(
    name="TitleCenter",
    parent=styles["Title"],
    alignment=TA_CENTER,
    fontSize=23,
    leading=28,
    textColor=colors.HexColor("#16324f"),
    spaceAfter=12,
))
styles.add(ParagraphStyle(
    name="Subtle",
    parent=styles["BodyText"],
    fontSize=8.8,
    leading=11,
    textColor=colors.HexColor("#566370"),
))
styles.add(ParagraphStyle(
    name="H1Custom",
    parent=styles["Heading1"],
    fontSize=15.5,
    leading=19,
    textColor=colors.HexColor("#16324f"),
    spaceBefore=6,
    spaceAfter=8,
))
styles.add(ParagraphStyle(
    name="H2Custom",
    parent=styles["Heading2"],
    fontSize=11.5,
    leading=14,
    textColor=colors.HexColor("#234e70"),
    spaceBefore=8,
    spaceAfter=4,
))
styles.add(ParagraphStyle(
    name="BodyTight",
    parent=styles["BodyText"],
    fontSize=8.8,
    leading=11.5,
    spaceAfter=4,
))
styles.add(ParagraphStyle(
    name="BulletTight",
    parent=styles["BodyText"],
    fontSize=8.4,
    leading=10.8,
    leftIndent=10,
    firstLineIndent=-6,
    bulletIndent=0,
    spaceAfter=2.5,
))
styles.add(ParagraphStyle(
    name="Tiny",
    parent=styles["BodyText"],
    fontSize=7.3,
    leading=9,
    textColor=colors.HexColor("#4f5b66"),
))
styles.add(ParagraphStyle(
    name="TinyHeader",
    parent=styles["BodyText"],
    fontSize=7.3,
    leading=9,
    textColor=colors.white,
))
styles.add(ParagraphStyle(
    name="Callout",
    parent=styles["BodyText"],
    fontSize=9,
    leading=12,
    backColor=colors.HexColor("#fff4d6"),
    borderColor=colors.HexColor("#e5b454"),
    borderWidth=0.7,
    borderPadding=7,
    textColor=colors.HexColor("#4a3410"),
    spaceAfter=8,
))
styles.add(ParagraphStyle(
    name="Good",
    parent=styles["BodyText"],
    fontSize=8.8,
    leading=11.5,
    backColor=colors.HexColor("#e9f7ef"),
    borderColor=colors.HexColor("#54a36d"),
    borderWidth=0.5,
    borderPadding=6,
    textColor=colors.HexColor("#143d27"),
    spaceAfter=6,
))


def P(text, style="BodyTight"):
    return Paragraph(text, styles[style])


def bullet(text):
    return Paragraph("- " + text, styles["BulletTight"])


def section(title):
    return [Paragraph(title, styles["H1Custom"]),
            HRFlowable(width="100%", color=colors.HexColor("#d7dee8"), thickness=0.7),
            Spacer(1, 5)]


def mini_table(rows, widths=None, font=7.6, header=True):
    data = []
    for r_idx, row in enumerate(rows):
        row_style = styles["TinyHeader"] if header and r_idx == 0 else styles["Tiny"]
        data.append([Paragraph(str(c), row_style) for c in row])
    t = Table(data, colWidths=widths, hAlign="LEFT", repeatRows=1 if header else 0)
    ts = [
        ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#d5dbe5")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ("FONTSIZE", (0, 0), (-1, -1), font),
    ]
    if header:
        ts.extend([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#16324f")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ])
    else:
        ts.append(("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f8fafc")))
    t.setStyle(TableStyle(ts))
    return t


class Diagram(Flowable):
    def __init__(self, kind, width=500, height=230):
        Flowable.__init__(self)
        self.kind = kind
        self.width = width
        self.height = height

    def wrap(self, availWidth, availHeight):
        self.width = min(self.width, availWidth)
        return self.width, self.height

    def box(self, c, x, y, w, h, label, fill, stroke="#234e70", fs=7.4):
        c.setStrokeColor(colors.HexColor(stroke))
        c.setFillColor(colors.HexColor(fill))
        c.roundRect(x, y, w, h, 5, stroke=1, fill=1)
        c.setFillColor(colors.HexColor("#14213d"))
        c.setFont("Helvetica-Bold", fs)
        lines = self.wrap_label(label, w - 10, fs)
        total = len(lines) * (fs + 1)
        ty = y + h / 2 + total / 2 - fs
        for line in lines:
            c.drawCentredString(x + w / 2, ty, line)
            ty -= fs + 1

    def wrap_label(self, text, maxw, fs):
        parts = text.split()
        lines, cur = [], ""
        for p in parts:
            cand = p if not cur else cur + " " + p
            if stringWidth(cand, "Helvetica-Bold", fs) <= maxw:
                cur = cand
            else:
                if cur:
                    lines.append(cur)
                cur = p
        if cur:
            lines.append(cur)
        return lines[:4]

    def arrow(self, c, x1, y1, x2, y2, label=None, color="#4f6f8f", dash=None):
        c.setStrokeColor(colors.HexColor(color))
        c.setFillColor(colors.HexColor(color))
        c.setLineWidth(1.0)
        if dash:
            c.setDash(dash)
        c.line(x1, y1, x2, y2)
        c.setDash()
        import math
        ang = math.atan2(y2 - y1, x2 - x1)
        ah = 6
        pts = [
            (x2, y2),
            (x2 - ah * math.cos(ang - 0.45), y2 - ah * math.sin(ang - 0.45)),
            (x2 - ah * math.cos(ang + 0.45), y2 - ah * math.sin(ang + 0.45)),
        ]
        p = c.beginPath()
        p.moveTo(*pts[0])
        p.lineTo(*pts[1])
        p.lineTo(*pts[2])
        p.close()
        c.drawPath(p, fill=1, stroke=0)
        if label:
            c.setFont("Helvetica", 6.8)
            c.setFillColor(colors.HexColor("#394b59"))
            c.drawCentredString((x1 + x2) / 2, (y1 + y2) / 2 + 5, label)

    def draw(self):
        c = self.canv
        c.setFillColor(colors.HexColor("#f8fafc"))
        c.roundRect(0, 0, self.width, self.height, 8, stroke=0, fill=1)
        if self.kind == "architecture":
            self.draw_arch(c)
        elif self.kind == "sequence":
            self.draw_sequence(c)
        elif self.kind == "aws":
            self.draw_aws(c)
        elif self.kind == "deploy":
            self.draw_deploy(c)

    def draw_arch(self, c):
        w = self.width
        self.box(c, 18, 155, 88, 45, "Browser dashboard HTML/CSS/JS Canvas", "#d9edf7")
        self.box(c, 143, 155, 95, 45, "FastAPI app on port 8000", "#dff3e3")
        self.box(c, 278, 155, 105, 45, "TrafficEngine global in-memory orchestrator", "#e8e2f4")
        self.box(c, 418, 155, 78, 45, "JSON API responses", "#fce8c8")
        self.arrow(c, 106, 178, 143, 178, "fetch")
        self.arrow(c, 238, 178, 278, 178, "calls")
        self.arrow(c, 383, 178, 418, 178, "returns")
        self.arrow(c, 418, 160, 106, 160, "JSON / static files", dash=[2, 2])
        self.box(c, 35, 70, 92, 45, "SUMO CSV trajectories_full.csv", "#f7d7dc")
        self.box(c, 155, 70, 92, 45, "SUMO XML network.net.xml", "#f7d7dc")
        self.box(c, 275, 70, 92, 45, "SUMO XML routes.rou.xml", "#f7d7dc")
        self.box(c, 392, 72, 88, 41, "DriverModel instructions", "#eaf3d2")
        self.arrow(c, 81, 115, 306, 155, "startup load")
        self.arrow(c, 201, 115, 315, 155, "")
        self.arrow(c, 321, 115, 330, 155, "")
        self.arrow(c, 392, 92, 365, 155, "turns")
        self.box(c, 135, 14, 103, 38, "ACOEngine graph, congestion, pheromones", "#d8f0ef")
        self.box(c, 285, 14, 103, 38, "PSOEngine signal phase swarm", "#e9ddf6")
        self.arrow(c, 320, 155, 190, 52, "route optimization")
        self.arrow(c, 336, 155, 337, 52, "signal optimization")

    def draw_sequence(self, c):
        actors = ["Frontend", "FastAPI", "TrafficEngine", "ACOEngine", "PSOEngine", "Data files"]
        xs = [38, 125, 215, 305, 395, 472]
        for x, a in zip(xs, actors):
            self.box(c, x - 34, 188, 68, 25, a, "#e5eef8", fs=6.8)
            c.setStrokeColor(colors.HexColor("#b4c0cf"))
            c.line(x, 184, x, 18)
        events = [
            (472, 125, 168, "startup load CSV/XML"),
            (38, 125, 144, "GET /api/meta, /vehicles"),
            (125, 215, 126, "get_vehicles_at(t)"),
            (38, 125, 108, "GET /api/route-plan"),
            (125, 215, 90, "validate edges, fetch vehicles"),
            (215, 305, 72, "update congestion; 40 ant walks"),
            (305, 215, 54, "best path or no path"),
            (215, 395, 38, "/api/optimize only: active junctions + swarm"),
            (125, 38, 22, "JSON route, ETA, edge details, instructions"),
        ]
        for x1, x2, y, lab in events:
            self.arrow(c, x1, y, x2, y, lab)

    def draw_aws(self, c):
        self.box(c, 18, 150, 82, 42, "Users / browser clients", "#d9edf7")
        self.box(c, 130, 150, 82, 42, "Route 53 + ALB", "#e8f3d6")
        self.box(c, 244, 150, 100, 42, "ECS Fargate service running FastAPI", "#dff3e3")
        self.box(c, 380, 150, 100, 42, "CloudWatch logs and metrics", "#fce8c8")
        self.arrow(c, 100, 171, 130, 171, "HTTPS")
        self.arrow(c, 212, 171, 244, 171, "HTTP")
        self.arrow(c, 344, 171, 380, 171, "logs")
        self.box(c, 80, 75, 102, 42, "S3 or EFS for SUMO data files", "#f7d7dc")
        self.box(c, 220, 75, 118, 42, "Optional ElastiCache for shared route/cache state", "#e9ddf6")
        self.box(c, 372, 75, 100, 42, "Optional RDS/Aurora for persisted metadata", "#e9ddf6")
        self.arrow(c, 288, 150, 133, 117, "load assets")
        self.arrow(c, 294, 150, 279, 117, "shared state")
        self.arrow(c, 311, 150, 422, 117, "persistence")
        self.box(c, 160, 16, 210, 36, "Note: Redis/Postgres/job queue are suggested extensions only; not used by current code.", "#fff4d6")

    def draw_deploy(self, c):
        steps = [
            ("Local repo", "Python source + SUMO data"),
            ("Containerize", "Not yet implemented: Dockerfile"),
            ("Registry", "Push image to ECR"),
            ("Deploy", "ECS service behind ALB"),
            ("Operate", "CloudWatch, alarms, autoscaling")
        ]
        x = 18
        for i, (a, b) in enumerate(steps):
            self.box(c, x, 122, 82, 45, a + " " + b, "#e5eef8" if i != 1 else "#fff4d6", fs=6.7)
            if i < len(steps) - 1:
                self.arrow(c, x + 82, 145, x + 112, 145, "")
            x += 112
        self.box(c, 40, 48, 440, 38, "Current runnable path: pip install -r requirements.txt; python run_server.py; browser uses http://localhost:8000", "#dff3e3")


def header_footer(canvas, doc):
    canvas.saveState()
    canvas.setFont("Helvetica", 7.5)
    canvas.setFillColor(colors.HexColor("#73808c"))
    canvas.drawString(MARGIN, 22, "Codebase-grounded interview study guide - ACO-for-ITS repository audit")
    canvas.drawRightString(PAGE_W - MARGIN, 22, f"Page {doc.page}")
    canvas.restoreState()


def add_title(story):
    story.append(Spacer(1, 70))
    story.append(P("Codebase Interview Study Guide", "TitleCenter"))
    story.append(P("Repository audit for ACO-for-ITS, with requested Reliable Job Queue claims explicitly checked", "Subtle"))
    story.append(Spacer(1, 18))
    story.append(P(
        "<b>Reality check:</b> the current workspace is not the TypeScript / Node.js / Redis / PostgreSQL / Docker job queue described in the request. "
        "The repository contains a Python FastAPI intelligent transportation simulation using ACO, PSO, Pandas, NumPy, SUMO data files, and a vanilla JS canvas frontend. "
        "This PDF therefore prepares you to defend the project that is actually present, and flags every requested queue feature that is not implemented here.",
        "Callout"))
    story.append(mini_table([
        ["Requested queue capability", "Evidence in this repo", "Interview-safe answer"],
        ["TypeScript / Node.js", "No package.json, tsconfig.json, or .ts files found. requirements.txt lists fastapi, uvicorn, pandas, numpy, python-multipart.", "Not implemented in this repo."],
        ["Redis queue + Lua atomic scripts", "No Redis config, Lua scripts, Docker services, or Redis client usage found.", "Do not claim Redis/Lua behavior from this codebase."],
        ["PostgreSQL persistence", "No database migrations, SQL, ORM, or Postgres service found.", "Persistence is file-backed SUMO data plus in-memory runtime state."],
        ["Visibility timeout, exponential backoff, DLQ, idempotency keys", "No queue worker lifecycle code found.", "These are not implemented here; discuss only as a suggested extension."],
        ["Docker Compose", "No Dockerfile or docker-compose file found.", "Local run path is pip install and python run_server.py."]
    ], widths=[120, 230, 150]))
    story.append(Spacer(1, 8))
    story.append(P("Primary source anchors: README.md; requirements.txt; run_server.py; config/settings.py; src/backend/api/main.py; src/backend/core/traffic_engine.py; src/backend/optimization/aco_engine.py; src/backend/optimization/pso_engine.py; src/frontend/assets/js/app.js; docs/algorithm_comparison.md.", "Tiny"))
    story.append(PageBreak())


def add_overview(story):
    story.extend(section("1. Project Overview"))
    story.append(P("<b>Plain language:</b> ACO-ITS replays real traffic simulation data, shows vehicles on a map, and computes smarter routes through congestion. It is a demo/interview-scale intelligent transportation system: drivers or operators can inspect live vehicle positions, ask for route advice, and visualize congestion-aware optimization.", "BodyTight"))
    story.append(P("<b>Technical language:</b> the FastAPI backend loads SUMO trajectory CSV plus network/routes XML at startup, stores graph and vehicle state in memory, exposes JSON endpoints, and uses Ant Colony Optimization for route selection plus Particle Swarm Optimization for traffic signal phase tuning. The frontend polls the API every 800 ms and renders an animated canvas HUD.", "BodyTight"))
    story.append(P("<b>Who uses it:</b> a demo user, transportation systems student, traffic optimization researcher, or interviewer evaluating bio-inspired optimization on a road network.", "BodyTight"))
    story.append(P("<b>Done looks like:</b> server starts, data loads, the dashboard connects at localhost:8000, vehicles render by timestep, a user can request origin/destination routes, ACO returns path/ETA/edge congestion, and PSO convergence can be observed.", "BodyTight"))
    story.append(mini_table([
        ["Implemented behavior", "Where it appears"],
        ["Server launches Uvicorn on 0.0.0.0:8000 with reload.", "run_server.py:16-19"],
        ["Startup loads trajectories_full.csv, network.net.xml, and routes.rou.xml.", "src/backend/api/main.py:46-61"],
        ["Endpoints include /api/meta, /api/vehicles, /api/route-plan, /api/optimize, /api/pheromones, /api/convergence.", "src/backend/api/main.py:72-323"],
        ["Frontend polls localhost:8000 every 800 ms and animates with requestAnimationFrame.", "src/frontend/assets/js/app.js:10-11, 596-699"]
    ], widths=[250, 250]))


def add_architecture(story):
    story.extend(section("2. System Architecture"))
    story.append(P("<b>Implemented architecture diagram</b>", "H2Custom"))
    story.append(Diagram("architecture", height=220))
    story.append(Spacer(1, 8))
    story.append(P("<b>Core route/optimization sequence</b>", "H2Custom"))
    story.append(Diagram("sequence", height=220))
    story.append(P("<b>Design decisions in the current code</b>", "H2Custom"))
    rows = [
        ["Decision", "How it works now", "Why this choice / trade-off"],
        ["In-memory engines", "main.py creates one global TrafficEngine and DriverModel. Startup populates Pandas dataframes, edge maps, true routes, ACO, and PSO.", "Good for demo latency and simple local setup. Trade-off: state is process-local; multiple workers would diverge."],
        ["SUMO files as source of truth", "TrafficEngine parses CSV trajectory rows plus XML network/routes.", "Avoids building a real ingestion pipeline. Trade-off: large startup load and no live data persistence."],
        ["Closest timestep lookup", "get_vehicles_at uses numpy.searchsorted over available_times.", "Fast deterministic replay for arbitrary slider positions. Trade-off: not event-driven streaming."],
        ["ACO route probability", "Each ant scores neighbors using pheromone^ALPHA times inverse estimated remaining travel time^BETA.", "Balances learned path preference with congestion/geometry heuristic. Trade-off: probabilistic, not guaranteed shortest path."],
        ["Travel time formula", "length / max(1.0, 13.89 - congestion * 1.5).", "Simple congestion penalty. Trade-off: hand-tuned model, not calibrated traffic physics."],
        ["Pheromone evaporation/deposit", "Each optimize cycle multiplies pheromone by 0.9, floors at 0.01, then deposits Q/cost on best paths.", "Prevents stale routes dominating forever. Trade-off: constants live in engine file and need tuning."],
        ["Route fallback", "If ACO route planning fails, route-plan searches historical true_routes for an origin/destination segment.", "Improves demo reliability. Trade-off: only works if historical data contains the segment."],
        ["PSO active junction cap", "run_optimization selects active junctions and caps to 20.", "Keeps per-timestep compute bounded. Trade-off: ignores some junctions under dense traffic."],
        ["Frontend polling", "JS polls meta/network/vehicles/advice and interpolates positions between snapshots.", "Simple realtime feel without WebSockets. Trade-off: polling load rises with clients."]
    ]
    story.append(mini_table(rows, widths=[86, 220, 194]))
    story.append(P("<b>Requested queue design decisions:</b> visibility timeouts, Lua atomicity, exponential backoff, dead letter recovery, and idempotency keys are <b>not implemented</b> in this repository. Any discussion of them should be labeled as a proposed separate Reliable Job Queue project, not as this code.", "Callout"))


def add_stack(story):
    story.extend(section("3. Technology Stack Justification"))
    rows = [
        ["Tech", "Why it fits current code", "Why not common alternatives", "Accepted trade-offs"],
        ["Python + FastAPI", "Fast to expose async-style JSON APIs and serve static dashboard.", "Node/TypeScript would fit web teams, but this project is algorithm/data heavy and uses Pandas/NumPy directly.", "GIL/process-local state; compute-heavy endpoints can block without worker/process design."],
        ["Pandas + NumPy", "Efficient CSV loading, timestep indexing, vector-ish data handling.", "Plain lists would be simpler but slower and clumsier for trajectory replay.", "Large memory footprint for trajectories_full.csv."],
        ["SUMO data files", "Real road network, route, and trajectory inputs for an academic ITS demo.", "A live simulator or streaming telemetry would be more realistic but much more operationally complex.", "File-backed, batch-loaded, no live ingestion."],
        ["Vanilla JS + Canvas", "Direct high-frequency rendering of vehicles/routes with low framework overhead.", "React/Vue would help component structure but add complexity for a canvas-first HUD.", "Manual state management and DOM updates."],
        ["No Redis/PostgreSQL/Docker", "Not used by the actual repo.", "Redis/RabbitMQ/SQS/Postgres choices do not apply to current implementation.", "Production deployment and persistence need extra design."]
    ]
    story.append(mini_table(rows, widths=[82, 145, 155, 118]))


def add_scalability(story):
    story.extend(section("4. Scalability: Anticipate Interview Questions"))
    story.append(P("<b>Horizontal scaling:</b> possible only for read/demo traffic if every instance loads the same data and you accept independent ACO/PSO state. For consistent global pheromone/convergence state, you would need shared storage/state coordination or route requests pinned to a single instance.", "BodyTight"))
    rows = [
        ["Load level", "What likely breaks first", "Reason", "Mitigation"],
        ["10x clients", "Frontend polling and API CPU", "Each browser polls vehicles/advice roughly every 800 ms.", "Cache /api/network-geometry and /api/edges; consider WebSocket/SSE fanout; add CDN for static files."],
        ["10x data size", "Startup time and memory", "Pandas loads large CSV into process memory and XML parsers build maps.", "Columnar storage, precomputed binary/Parquet, chunking, or database-backed time partitions."],
        ["100x route requests", "ACO compute in request path", "/api/route-plan runs 40 ant walks synchronously.", "Background precomputation, async worker pool, cache hot OD routes, cap complexity by graph partition."],
        ["100x optimizer scope", "PSO/ACO state and CPU", "Active junctions capped; broader optimization grows with ants * OD pairs and particles * junctions * iterations.", "Shard by geographic region, bound per-request budget, run scheduled optimization."],
        ["1000x / multi-instance", "Divergent in-memory state", "Pheromone, PSO bests, and histories live inside each Python process.", "Shared state store, single optimizer leader, or partitioned regional services with merge rules."]
    ]
    story.append(mini_table(rows, widths=[70, 125, 170, 135]))
    story.append(P("<b>Bottlenecks to name honestly:</b> process-local global mutable state, CPU-bound ACO/PSO inside API calls, CSV/XML startup loading, Pandas memory usage, per-client polling, and no load tests in the repo.", "Good"))
    story.append(P("<b>Sharding/partitioning idea:</b> split the road graph by geographic tiles or connected subgraphs. Each shard owns its edge congestion, pheromone map, active junction PSO, and route cache. Cross-shard routes need boundary nodes and a higher-level planner.", "BodyTight"))


def add_aws(story):
    story.extend(section("5. AWS Deployment Mapping"))
    story.append(P("<b>AWS component diagram for the current ACO-ITS app</b>", "H2Custom"))
    story.append(Diagram("aws", height=210))
    rows = [
        ["Area", "Recommended mapping", "Why / when to change"],
        ["Compute", "ECS Fargate service for FastAPI.", "Fits stateless-ish containerized API and avoids Kubernetes overhead. EKS only if the wider org already runs Kubernetes; EC2 if you need custom host tuning or GPU/native simulator control."],
        ["Load balancing", "Application Load Balancer in public subnets forwarding to private ECS tasks.", "Simple HTTP routing and health checks."],
        ["Data files", "S3 for source SUMO files; EFS if tasks need shared mounted files; image build may bake smaller static assets.", "Current code expects local filesystem paths, so production needs a startup sync or mounted volume."],
        ["Database", "No DB currently. RDS PostgreSQL if you add users, saved runs, audit logs, route plans. Aurora when write/read scale or availability requirements outgrow standard RDS.", "Do not claim current Postgres persistence."],
        ["Redis", "Not needed by current code. ElastiCache could cache route results or share pheromone snapshots; MemoryDB only if Redis durability becomes central.", "Current ACO state is in process memory."],
        ["IAM", "Task role with read access to S3 data bucket, CloudWatch logs, and secrets if added.", "Least privilege; no hardcoded secrets."],
        ["Observability", "CloudWatch logs/metrics/alarms first. Add OpenTelemetry/X-Ray for request tracing; Prometheus/Grafana if self-hosted metrics are preferred.", "Current repo has print logs only."]
    ]
    story.append(mini_table(rows, widths=[82, 210, 208]))
    story.append(P("<b>If replacing a separate custom job queue with SQS + DLQ:</b> that discussion is a suggested extension only. You would gain managed durability, visibility timeouts, retries, DLQ redrive, autoscaling metrics, IAM integration, and less Redis/Postgres operational burden. You would lose custom Lua-level atomic workflows, custom scheduling/backoff semantics, local Redis data structures, and fine-grained queue internals unless rebuilt around SQS attributes and consumer logic.", "Callout"))


def add_prod(story):
    story.extend(section("6. Production Readiness"))
    rows = [
        ["Gap", "Current state", "Production answer"],
        ["Monitoring/alerting", "No metrics instrumentation or alarms.", "Add request latency/error metrics, optimizer duration, data-load status, memory, CPU, route failure rate, and dashboard availability alarms."],
        ["Backpressure", "Route and optimize endpoints run compute directly.", "Add concurrency limits, timeouts, request budgets, caching, and async job handling for expensive optimization."],
        ["Graceful shutdown", "No explicit shutdown lifecycle.", "Stop accepting traffic, finish in-flight requests, flush final metrics/state snapshots if state persistence is added."],
        ["Failover", "No Redis/Postgres; process memory lost on restart.", "For current app, reload from SUMO files. For future shared state, persist snapshots and make optimizers idempotent/replayable."],
        ["Security", "CORS allows all origins; no auth; no secrets model.", "Restrict CORS, add auth if exposed, put tasks in private subnets, use TLS, IAM roles, and Secrets Manager for future credentials."],
        ["Testing", "No tests discovered.", "Add unit tests for ACO/PSO formulas, API tests, data fixture tests, and load/chaos tests for optimizer endpoints."],
        ["Config consistency", "settings.py constants differ from engine-local constants.", "Use one config source and inject into engines so interview answers match runtime behavior."],
        ["Data size", "Large simulation files stored locally.", "Move raw data to object storage; keep repo lightweight; validate checksums and load failures."]
    ]
    story.append(mini_table(rows, widths=[90, 170, 240]))


def add_workflow(story):
    story.extend(section("7. Workflow / Operational Flow"))
    story.append(P("<b>Current local workflow</b>", "H2Custom"))
    story.append(Diagram("deploy", height=190))
    story.append(P("<b>Current commands:</b> install dependencies with <font name='Courier'>pip install -r requirements.txt</font>, download data if missing with <font name='Courier'>python data/simulation/download_data.py</font>, and run <font name='Courier'>python run_server.py</font>. Static frontend is mounted by FastAPI when the frontend directory exists.", "BodyTight"))
    story.append(P("<b>Not yet implemented:</b> Dockerfile, docker-compose.yml, CI config, automated tests, migrations, container registry publishing, production health checks, blue/green deployment, or infrastructure-as-code.", "Callout"))


def add_gotchas(story):
    story.extend(section("8. Likely Gotcha Questions"))
    qas = [
        ("Your prompt says TypeScript/Redis/Postgres queue. Where is that in the repo?", "It is not in this workspace. This repo is a Python FastAPI ACO/PSO traffic optimization project. I should not claim Redis, Postgres, Lua, visibility timeouts, backoff, DLQ, or idempotency from this code."),
        ("What data does the app load at startup?", "trajectories_full.csv for vehicle positions, network.net.xml for edges/geometry, and routes.rou.xml for historical vehicle routes."),
        ("Where is state stored?", "In memory: TrafficEngine owns ACOEngine, PSOEngine, edge maps, routes, and last results. There is no database persistence."),
        ("What happens if the process restarts?", "It reloads from local SUMO files and loses runtime pheromone/PSO history. That is acceptable for a demo, not for production continuity."),
        ("How does route planning use congestion?", "ACO updates edge_congestion from current vehicles, then travel time uses length divided by max(1.0, 13.89 - congestion * 1.5)."),
        ("Is ACO guaranteed to find the shortest route?", "No. It is probabilistic and optimized for congestion-aware exploration. The code can fall back to a historical route segment if no ACO path is found."),
        ("Why cap ACO/PSO work?", "The API executes optimization in-process. Caps like 10 OD pairs, 20 ants per OD, and 20 active junctions keep latency bounded."),
        ("Which hyperparameters are actually used?", "Engine-local constants in aco_engine.py and pso_engine.py drive runtime behavior. settings.py has some differing values, which is a config drift issue."),
        ("Does the frontend receive live streaming updates?", "No. It polls every 800 ms and interpolates vehicle positions between snapshots."),
        ("How is V2V communication modeled?", "Only in frontend simulation: nearby vehicles within 150 m can trigger probabilistic congestion toast alerts. It is not a network protocol."),
        ("How are turn instructions generated?", "DriverModel compares edge geometry vectors and uses cross/dot products to classify straight/left/right turns."),
        ("How does PSO fitness work?", "It approximates waiting as congestion * (1 - green_time / PHASE_MAX) per junction. It is simplified, not a full traffic signal simulator."),
        ("Can this scale with multiple Uvicorn workers?", "It can serve requests, but each worker has its own ACO/PSO state, so pheromones and convergence diverge."),
        ("What is the largest production risk?", "Compute-heavy optimization and large file-backed state in the request-serving process, with no tests/metrics/backpressure."),
        ("Why not use Redis here?", "Redis is not needed for the current single-process demo. It could help share route caches/pheromone snapshots in production, but it is not present now."),
        ("Why not PostgreSQL?", "The current data source is SUMO files and runtime state is transient. Postgres would be useful for persisted experiments, saved route plans, users, and audit logs."),
        ("Why not Docker Compose?", "There is no Compose setup. For production, first add Dockerfile, healthcheck, data mounting/sync, and environment-based config."),
        ("What testing would you add first?", "Unit tests for travel-time, pheromone update, ant-walk edge cases, PSO fitness bounds, API tests with tiny fixtures, then load tests for /api/route-plan."),
        ("What would you say if asked about dead letter recovery?", "This repository has no job queue or DLQ. I would describe it only as a future architecture option, not as implemented behavior."),
        ("What improvement gives the most interview value?", "Unify config, add a tiny fixture test suite, add Dockerfile/Compose, and add metrics around optimizer latency and route failure rate.")
    ]
    rows = [["Question", "Concise honest answer"]] + [[q, a] for q, a in qas]
    story.append(mini_table(rows, widths=[190, 310], font=7.2))


def add_cheat_sheet(story):
    story.append(PageBreak())
    story.extend(section("One-Page Cheat Sheet"))
    story.append(P("<b>Thesis:</b> ACO-ITS is a FastAPI + SUMO + ACO/PSO traffic optimization demo. It is not the Reliable Job Queue project described in the request.", "Good"))
    rows = [
        ["Topic", "Say this"],
        ["Problem", "Help route vehicles through congestion and visualize traffic state from SUMO simulation data."],
        ["Architecture", "Browser canvas polls FastAPI; FastAPI uses global TrafficEngine; TrafficEngine loads CSV/XML and delegates to ACOEngine, PSOEngine, DriverModel."],
        ["ACO", "Graph from historical route edges; congestion from current lane counts; neighbor score = pheromone^alpha * inverse estimated travel time^beta; evaporate by 10 percent; deposit Q/cost."],
        ["PSO", "Particles represent green-phase durations for active junctions; fitness approximates waiting time; caps keep it demo-real-time."],
        ["Data", "trajectories_full.csv, network.net.xml, routes.rou.xml; loaded at startup; no DB."],
        ["Frontend", "Vanilla JS + Canvas; polls every 800 ms; interpolates positions; renders route, vehicle dots, and V2V-style alerts."],
        ["Limitations", "No TypeScript, Redis, Postgres, Docker, Lua, DLQ, idempotency, tests, metrics, auth, or production failover in this repo."],
        ["Scaling answer", "Single-process state is the main constraint. Scale by partitioning graph regions, caching/precomputing routes, sharing state externally, and moving compute off request path."],
        ["AWS answer", "ECS Fargate + ALB + S3/EFS + CloudWatch first. Add RDS/ElastiCache only when persistence/shared state is designed."],
        ["Best honest gotcha", "Do not overclaim. Say: 'That queue system is not in this repository; this repo is the ACO-ITS app. For a production queue I would design separate Redis/SQS/Postgres semantics.'"]
    ]
    story.append(mini_table(rows, widths=[95, 405], font=7.5))
    story.append(P("<b>Fast source map:</b> startup/API main.py:46-323; engine orchestration traffic_engine.py:38-255; ACO details aco_engine.py:12-161; PSO details pso_engine.py:11-130; frontend polling app.js:10-11 and 596-699; benchmark summary docs/algorithm_comparison.md.", "Tiny"))


def build():
    doc = SimpleDocTemplate(
        OUT,
        pagesize=A4,
        rightMargin=MARGIN,
        leftMargin=MARGIN,
        topMargin=38,
        bottomMargin=36,
        title="Codebase Interview Study Guide",
        author="Codex",
    )
    story = []
    add_title(story)
    add_overview(story)
    story.append(PageBreak())
    add_architecture(story)
    story.append(PageBreak())
    add_stack(story)
    add_scalability(story)
    story.append(PageBreak())
    add_aws(story)
    add_prod(story)
    story.append(PageBreak())
    add_workflow(story)
    add_gotchas(story)
    add_cheat_sheet(story)
    doc.build(story, onFirstPage=header_footer, onLaterPages=header_footer)


if __name__ == "__main__":
    build()
