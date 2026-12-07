import { tool } from "@opencode-ai/plugin"
import {
  readFileSync, mkdirSync, writeFileSync, existsSync, appendFileSync, readdirSync, copyFileSync, cpSync,
  statSync, renameSync, rmSync,
} from "fs"
import { parse as parseYaml } from "yaml"
import { join, basename } from "path"

// Filled in by dlab/parallel_tool.py with dlab/data/parallel_agent.schema.json (config fields, defaults,
// validation rules and the per-instance run states) and the name patterns of dlab/names.py. Nothing in
// this file repeats a default, a limit or a transition: they all come from here.
const EMBEDDED: Embedded = __DLAB_EMBEDDED__

type Status = "pending" | "running" | "retrying" | "succeeded" | "failed" | "timed_out"
type Outcome = "succeeded" | "failed" | "timed_out"

interface FieldSpec {
  type: string
  required: boolean
  default?: unknown
  min?: number
  max?: number
  max_items?: number
  max_length?: number
  values?: string[]
  placeholder?: string
}

interface Embedded {
  schema: {
    fields: Record<string, FieldSpec>
    instance_states: { initial: Status; terminal: Status[]; transitions: Array<[Status, Status]> }
  }
  ident: string
  model_id: string
}

interface Config {
  name: string
  description: string
  default_model: string
  instance_models?: string[]
  timeout_minutes: number
  failure_behavior: "continue" | "fail_fast" | "retry"
  max_retries: number
  max_instances: number
  consolidate_min_succeeded: number
  subagent_suffix_prompt: string
  summarizer_prompt: string
  summarizer_model?: string
}

interface HistoryEntry { status: Status; at: string; reason?: string }

interface Instance {
  id: string
  dir: string
  logFile: string
  model: string
  prompt: string
  status: Status
  attempts: number
  exit_code: number | null
  signal: string | null
  error: string | null
  history: HistoryEntry[]
  proc: ReturnType<typeof Bun.spawn> | null
}

interface Run {
  agent: string
  runDir: string
  statePath: string
  config: Config
  instances: Instance[]
  cancelled: string | null
  live: Set<ReturnType<typeof Bun.spawn>>
  consolidator: Record<string, unknown>
  startedAt: string
  finishedAt: string | null
}

const FIELDS = EMBEDDED.schema.fields
const STATES = EMBEDDED.schema.instance_states
const TRANSITIONS: ReadonlySet<string> = new Set(STATES.transitions.map(([a, b]) => `${a}->${b}`))
const TERMINAL: ReadonlySet<Status> = new Set(STATES.terminal)
const IDENT = new RegExp(`^(?:${EMBEDDED.ident})$`)
const MODEL_ID = new RegExp(`^(?:${EMBEDDED.model_id})$`)
const IDENT_RULE = "letters, digits, '-' or '_', starting with a letter or digit, max 64 chars"
const KILL_GRACE_MS = 2000
const PIPE_DRAIN_MS = 5000
const STATE_FILE = "state.json"

function fail(message: string): never {
  throw new Error(message)
}

function show(value: unknown): string {
  return JSON.stringify(value) ?? String(value)
}

// Names that become paths (agent and skill names) use exactly the alphabet of dlab.names.IDENT.
function checkName(kind: string, value: unknown): string {
  if (typeof value !== "string" || !IDENT.test(value)) {
    fail(`Invalid ${kind} ${show(value)}: ${IDENT_RULE}. Fix: rename it to match ${IDENT_RULE}.`)
  }
  return value
}

function checkModel(value: unknown): string {
  if (typeof value !== "string" || !MODEL_ID.test(value)) {
    fail(`Invalid model id ${show(value)}: provider/model, e.g. anthropic/claude-opus-5-5. ` +
      `Fix: rename it to match provider/model.`)
  }
  return value
}

function codePoints(text: string): number {
  return [...text].length
}

// Mirrors dlab/parallel_config.py::_check_field; both read the same schema.
function checkField(key: string, spec: FieldSpec, value: unknown): unknown {
  const where = `parallel agent field '${key}'`
  switch (spec.type) {
    case "agent_name":
      return checkName("agent name", value)
    case "model_id":
      return checkModel(value)
    case "model_id_list":
      if (!Array.isArray(value) || value.length > (spec.max_items ?? 32)) {
        fail(`${where} must be a list of at most ${spec.max_items} model ids. Fix: write it as a YAML list.`)
      }
      return value.map(checkModel)
    case "int":
      if (typeof value !== "number" || !Number.isInteger(value) || value < spec.min! || value > spec.max!) {
        fail(`${where} must be an integer from ${spec.min} to ${spec.max}, got ${show(value)}. ` +
          `Fix: set a whole number in that range.`)
      }
      return value
    case "number":
      if (typeof value !== "number" || !Number.isFinite(value) || value < spec.min! || value > spec.max!) {
        fail(`${where} must be a number from ${spec.min} to ${spec.max}, got ${show(value)}. ` +
          `Fix: set a number in that range.`)
      }
      return value
    case "enum":
      if (typeof value !== "string" || !spec.values!.includes(value)) {
        fail(`${where} must be one of ${show(spec.values)}, got ${show(value)}. Fix: use one of those values.`)
      }
      return value
    case "string":
      if (typeof value !== "string" || codePoints(value) > (spec.max_length ?? 1e6)) {
        fail(`${where} must be text of at most ${spec.max_length} characters. ` +
          `Fix: shorten it or quote it as a YAML string.`)
      }
      if (value.includes("\u0000")) {
        fail(`${where} contains a NUL character, which cannot be passed to opencode. Fix: remove the NUL character.`)
      }
      if (spec.placeholder && value && !value.includes(spec.placeholder)) {
        fail(`${where} must contain ${spec.placeholder}. Fix: add the placeholder where the summary file list ` +
          `should go.`)
      }
      return value
    default:
      return fail(`schema type ${show(spec.type)} of field '${key}' is unknown. Fix: regenerate the tool with dlab.`)
  }
}

function validateConfig(raw: unknown): Config {
  if (raw === null || typeof raw !== "object" || Array.isArray(raw)) {
    fail("Parallel agent config must be a YAML mapping. Fix: write key: value pairs.")
  }
  const given = raw as Record<string, unknown>
  const unknown = Object.keys(given).filter(k => !(k in FIELDS)).sort()
  if (unknown.length > 0) {
    fail(`Unknown parallel agent field(s) ${show(unknown)}. Fix: remove them; valid fields are ` +
      `${show(Object.keys(FIELDS).sort())}.`)
  }
  const out: Record<string, unknown> = {}
  for (const [key, spec] of Object.entries(FIELDS)) {
    if (given[key] !== undefined && given[key] !== null) {
      out[key] = checkField(key, spec, given[key])
    } else if (spec.required) {
      fail(`Parallel agent config is missing '${key}'. Fix: add it.`)
    } else if ("default" in spec) {
      out[key] = spec.default
    }
  }
  return out as unknown as Config
}

function now(): string {
  return new Date().toISOString()
}

// Write to a temporary file and rename it over the state file, so readers never see half a file.
function writeState(run: Run): void {
  const state = {
    agent: run.agent,
    run_dir: run.runDir,
    started_at: run.startedAt,
    finished_at: run.finishedAt,
    config: {
      timeout_minutes: run.config.timeout_minutes,
      failure_behavior: run.config.failure_behavior,
      max_retries: run.config.max_retries,
      consolidate_min_succeeded: run.config.consolidate_min_succeeded,
    },
    initial: STATES.initial,
    terminal: STATES.terminal,
    transitions: STATES.transitions,
    cancelled: run.cancelled,
    instances: run.instances.map(i => ({
      id: i.id, model: i.model, status: i.status, attempts: i.attempts, exit_code: i.exit_code,
      signal: i.signal, error: i.error, history: i.history,
    })),
    consolidator: run.consolidator,
  }
  const tmp = `${run.statePath}.tmp`
  writeFileSync(tmp, JSON.stringify(state, null, 2))
  renameSync(tmp, run.statePath)
}

// The only way an instance changes status: illegal moves are refused, legal ones are persisted.
function setStatus(run: Run, inst: Instance, to: Status, reason?: string): void {
  if (!TRANSITIONS.has(`${inst.status}->${to}`)) {
    fail(`Illegal parallel instance transition ${inst.status} -> ${to} for ${inst.id}. ` +
      `Fix: only the moves in instance_states.transitions of parallel_agent.schema.json are allowed.`)
  }
  inst.status = to
  inst.history.push(reason ? { status: to, at: now(), reason } : { status: to, at: now() })
  writeState(run)
}

function signalTree(proc: ReturnType<typeof Bun.spawn>, signal: NodeJS.Signals): void {
  try {
    process.kill(-proc.pid, signal) // the whole process group (spawned detached)
  } catch {
    try {
      proc.kill(signal)
    } catch {
      // already gone
    }
  }
}

// True when `promise` settles within `ms`; the timer is cleared either way so it never holds the process open.
async function within(promise: Promise<unknown>, ms: number): Promise<boolean> {
  let timer: ReturnType<typeof setTimeout> | undefined
  const expired = new Promise<boolean>(resolve => { timer = setTimeout(() => resolve(false), ms) })
  try {
    return await Promise.race([promise.then(() => true), expired])
  } finally {
    clearTimeout(timer)
  }
}

async function killTree(proc: ReturnType<typeof Bun.spawn>): Promise<void> {
  signalTree(proc, "SIGTERM")
  await within(proc.exited, KILL_GRACE_MS)
  signalTree(proc, "SIGKILL")
}

// Drain one pipe into its own file so the child can never block on a full pipe. stdout and stderr go to
// separate files: interleaving their chunks in one file would split NDJSON lines.
function pump(stream: ReadableStream<Uint8Array>, file: string) {
  const reader = stream.getReader()
  const done = (async () => {
    while (true) {
      const { done: end, value } = await reader.read()
      if (end) return
      appendFileSync(file, value)
    }
  })().catch(() => undefined)
  return { done, cancel: () => reader.cancel().catch(() => undefined) }
}

// Spawn opencode in its own process group, drain both pipes, and kill the whole group on timeout or after exit.
async function runProcess(
  run: Run, cwd: string, model: string, prompt: string, logFile: string,
  onSpawn: (proc: ReturnType<typeof Bun.spawn>) => void,
): Promise<{ outcome: Outcome; exitCode: number | null; signal: string | null }> {
  const proc = Bun.spawn(["opencode", "run", "--format", "json", "--log-level", "DEBUG", "--model", model, prompt], {
    cwd,
    stdin: "ignore",
    stdout: "pipe",
    stderr: "pipe",
    env: process.env, // Inherit PYTHONPATH and other env vars
    detached: true,
  })
  run.live.add(proc)
  onSpawn(proc)
  const pipes = [pump(proc.stdout as ReadableStream<Uint8Array>, logFile),
    pump(proc.stderr as ReadableStream<Uint8Array>, logFile.replace(/\.log$/, "") + ".stderr")]
  let timedOut = false
  const timer = setTimeout(() => {
    timedOut = true
    void killTree(proc)
  }, run.config.timeout_minutes * 60_000)
  try {
    await proc.exited
  } finally {
    clearTimeout(timer)
    signalTree(proc, "SIGKILL") // leftovers the process started
    run.live.delete(proc)
    if (!(await within(Promise.all(pipes.map(p => p.done)), PIPE_DRAIN_MS))) {
      pipes.forEach(p => p.cancel())
    }
  }
  const outcome: Outcome = timedOut ? "timed_out" : proc.exitCode === 0 ? "succeeded" : "failed"
  return { outcome, exitCode: proc.exitCode, signal: proc.signalCode ?? null }
}

// Stop every unsettled instance (fail_fast or abort). Each becomes failed; running processes are killed.
function cancel(run: Run, reason: string): void {
  if (run.cancelled) return
  run.cancelled = reason
  for (const inst of run.instances) {
    if (inst.status === "pending" || inst.status === "running") {
      setStatus(run, inst, "failed", `cancelled: ${reason}`)
    }
  }
  for (const proc of run.live) void killTree(proc)
}

async function runInstance(run: Run, inst: Instance, fullPrompt: string): Promise<void> {
  if (inst.status !== "pending") return
  if (run.cancelled) {
    setStatus(run, inst, "failed", `cancelled: ${run.cancelled}`)
    return
  }
  setStatus(run, inst, "running")
  while (true) {
    inst.attempts += 1
    let outcome: Outcome
    try {
      const res = await runProcess(run, inst.dir, inst.model, fullPrompt, inst.logFile, p => { inst.proc = p })
      outcome = res.outcome
      inst.exit_code = res.exitCode
      inst.signal = res.signal
    } catch (e) {
      inst.error = String(e)
      outcome = "failed"
    }
    inst.proc = null
    if (inst.status !== "running") return // cancelled while it ran
    if (outcome === "succeeded") {
      setStatus(run, inst, "succeeded")
      return
    }
    if (run.config.failure_behavior === "retry" && inst.attempts <= run.config.max_retries) {
      setStatus(run, inst, "retrying", `attempt ${inst.attempts} ${outcome}`)
      rmSync(join(inst.dir, "summary.md"), { force: true })
      setStatus(run, inst, "running", `attempt ${inst.attempts + 1}`)
      continue
    }
    setStatus(run, inst, outcome)
    if (run.config.failure_behavior === "fail_fast") cancel(run, `${inst.id} ${outcome}`)
    return
  }
}

// Helper: Copy directory contents excluding certain paths
function copyWorkDir(src: string, dest: string, exclude: string[]) {
  mkdirSync(dest, { recursive: true })
  for (const item of readdirSync(src)) {
    if (exclude.includes(item)) continue
    const srcPath = join(src, item)
    const destPath = join(dest, item)
    const stat = statSync(srcPath)
    if (stat.isDirectory()) {
      cpSync(srcPath, destPath, { recursive: true })
    } else {
      copyFileSync(srcPath, destPath)
    }
  }
}

const FRONTMATTER = /^---\r?\n([\s\S]*?)\r?\n---/

// Helper: Parse YAML frontmatter from agent markdown
function parseAgentFrontmatter(agentPath: string): Record<string, any> {
  const content = readFileSync(agentPath, "utf-8")
  const match = content.match(FRONTMATTER)
  if (!match) return {}
  const parsed = parseYaml(match[1])
  return parsed !== null && typeof parsed === "object" && !Array.isArray(parsed) ? parsed : {}
}

function agentSkills(frontmatter: Record<string, any>): string[] {
  const skills = frontmatter.skills ?? []
  if (!Array.isArray(skills)) {
    fail(`Agent frontmatter 'skills' must be a list of skill names, got ${show(skills)}. Fix: write it as a YAML list.`)
  }
  return skills.map(s => checkName("skill name", s))
}

// Rewrite `mode: subagent` to `mode: primary` inside the frontmatter only
// (OpenCode doesn't allow subagents to be the default_agent). The body is left untouched.
function promoteToPrimary(content: string): string {
  const match = FRONTMATTER.exec(content)
  if (!match) return content
  const start = match[0].indexOf(match[1])
  const block = match[1].split("\n").map(line => /^mode:\s*subagent\s*$/.test(line) ? "mode: primary" : line).join("\n")
  return content.slice(0, start) + block + content.slice(start + match[1].length)
}

// Helper: Build permission config from agent frontmatter tools
// Some permissions support nested objects (read, edit, glob, grep, list, bash, task, external_directory, lsp)
// Others only accept simple strings (todoread, todowrite, question, webfetch, websearch, codesearch, doom_loop)
function buildPermissionsFromFrontmatter(frontmatter: Record<string, any>): Record<string, any> {
  const tools = frontmatter.tools || {}

  return {
    // Permissions that support nested objects - use { "*": "action" } format
    "read": { "*": "allow" },
    "glob": { "*": "allow" },
    "grep": { "*": "allow" },
    "list": { "*": "allow" },
    "lsp": { "*": "allow" },
    "external_directory": { "*": "allow" },

    // Write/execute tools - based on frontmatter
    "edit": { "*": tools["edit"] === true ? "allow" : "deny" },
    "bash": { "*": tools["bash"] === true ? "allow" : "deny" },

    // Subagent spawning - deny
    "task": { "*": "deny" },

    // Simple string permissions
    "todoread": "allow",
    "todowrite": tools["edit"] === true ? "allow" : "deny",
    "question": "deny",
    "webfetch": "allow",
    "websearch": "allow",
    "codesearch": "allow",
    "doom_loop": "allow",
  }
}

// Helper: Setup minimal consolidator environment (read-only, no custom tools)
function setupConsolidator(runDir: string, srcOpencode: string, summarizerPrompt: string) {
  const destOpencode = join(runDir, ".opencode")

  // Create directories
  mkdirSync(join(destOpencode, "agents"), { recursive: true })

  // Create minimal consolidator agent from summarizer_prompt
  const consolidatorAgent = `---
description: Consolidator agent for comparing parallel agent results
mode: primary
tools:
  read: true
  edit: false
  bash: false
  parallel-agents: false
---

${summarizerPrompt}
`
  writeFileSync(join(destOpencode, "agents", "consolidator.md"), consolidatorAgent)

  // Copy and modify opencode.json
  const opconfig = JSON.parse(readFileSync(join(srcOpencode, "opencode.json"), "utf-8"))
  opconfig.default_agent = "consolidator"

  // Hardcoded read-only permissions for consolidator
  opconfig.permission = {
    // Read/discovery tools - always allowed
    "read": { "*": "allow" },
    "glob": { "*": "allow" },
    "grep": { "*": "allow" },
    "list": { "*": "allow" },
    "lsp": { "*": "allow" },
    "external_directory": { "*": "allow" },

    // Write/execute tools - always denied
    "edit": { "*": "deny" },
    "bash": { "*": "deny" },
    "task": { "*": "deny" },

    // Simple permissions
    "todoread": "allow",
    "todowrite": "deny",
    "question": "deny",
    "webfetch": "allow",
    "websearch": "allow",
    "codesearch": "allow",
    "doom_loop": "allow",
  }

  writeFileSync(join(destOpencode, "opencode.json"), JSON.stringify(opconfig, null, 2))

  // NOTE: Do NOT copy tools/ directory - consolidator has no custom tools
}

// Helper: Copy only allowed tools and declared skills based on agent frontmatter
function copyAllowedTools(srcOpencode: string, destOpencode: string, agentName: string,
  frontmatter: Record<string, any>, skills: string[]) {
  const agentPath = join(srcOpencode, "agents", `${agentName}.md`)
  const tools = frontmatter.tools || {}

  // Create dest directories
  mkdirSync(join(destOpencode, "agents"), { recursive: true })
  mkdirSync(join(destOpencode, "tools"), { recursive: true })

  // Copy opencode.json and package.json
  copyFileSync(join(srcOpencode, "opencode.json"), join(destOpencode, "opencode.json"))
  if (existsSync(join(srcOpencode, "package.json"))) {
    copyFileSync(join(srcOpencode, "package.json"), join(destOpencode, "package.json"))
  }

  // NOTE: Do NOT copy parallel_agents/ to subagents - only orchestrator needs it

  // Copy the target agent definition, converting subagent to primary mode
  writeFileSync(join(destOpencode, "agents", `${agentName}.md`), promoteToPrimary(readFileSync(agentPath, "utf-8")))

  // Copy only tools that are explicitly allowed (true in frontmatter)
  const srcTools = join(srcOpencode, "tools")
  if (existsSync(srcTools)) {
    for (const file of readdirSync(srcTools)) {
      const toolName = file.replace(/\.(ts|js)$/, "")
      // NEVER copy parallel-agents to subagents
      if (toolName === "parallel-agents") continue
      // Only copy if explicitly allowed
      if (tools[toolName] === true) {
        copyFileSync(join(srcTools, file), join(destOpencode, "tools", file))
      }
    }
  }

  // Copy skills declared in frontmatter (names already validated as identifiers)
  const srcSkills = join(srcOpencode, "skills")
  for (const skillName of skills) {
    const srcSkill = join(srcSkills, skillName)
    if (existsSync(srcSkill)) {
      cpSync(srcSkill, join(destOpencode, "skills", skillName), { recursive: true })
    }
  }
}

function setupInstance(cwd: string, inst: Instance, agent: string, frontmatter: Record<string, any>,
  skills: string[]): void {
  mkdirSync(inst.dir)

  // HACK: Initialize git repo to stop OpenCode config traversal to parent directories.
  // This is an EVIL HACK. OpenCode traverses up looking for .opencode/ configs and merges
  // them, causing subagents to see parent agents and get confused about their role.
  // Creating a .git dir makes OpenCode think this is a project root, stopping traversal.
  // TODO: Replace with proper solution when OpenCode supports disabling parent traversal.
  Bun.spawnSync(["git", "init"], { cwd: inst.dir, stdout: "ignore", stderr: "ignore" })

  // Copy entire work directory to instance (excluding special dirs)
  // This gives subagents access to all work done by the orchestrator so far
  copyWorkDir(cwd, inst.dir, [".opencode", "_opencode_logs", "parallel", ".state.json", ".git"])

  // Copy .opencode with ONLY allowed tools
  copyAllowedTools(join(cwd, ".opencode"), join(inst.dir, ".opencode"), agent, frontmatter, skills)

  // Set default agent AND build granular permissions from frontmatter
  const opconfigPath = join(inst.dir, ".opencode", "opencode.json")
  const opconfig = JSON.parse(readFileSync(opconfigPath, "utf-8"))
  opconfig.default_agent = agent
  opconfig.permission = buildPermissionsFromFrontmatter(frontmatter)
  writeFileSync(opconfigPath, JSON.stringify(opconfig, null, 2))
}

// Automatic subagent context (always added to prevent hangs and enforce workspace boundaries).
// Prompts are joined by concatenation only, so any text in them reaches opencode unchanged.
function instancePrompt(instanceDir: string, prompt: string, suffix: string): string {
  const subagentContext = `IMPORTANT CONTEXT: You are running as a parallel subagent in non-interactive mode.

YOUR WORKING DIRECTORY: ${instanceDir}

CRITICAL OUTPUT RULES:
- Write ALL output files to the ROOT of your working directory
- Do NOT create subdirectories - write directly to: ${instanceDir}/
- Required outputs:
  - summary.md -> ${instanceDir}/summary.md
  - cleaned_data.parquet -> ${instanceDir}/cleaned_data.parquet (if applicable)
- You may READ files from absolute paths if mentioned in your prompt
- You must NEVER WRITE or EDIT files outside your working directory
- NEVER ask for permission or confirmation - all operations are pre-approved or pre-denied
- If an operation fails, report the error and continue with alternatives

`
  return subagentContext + prompt + "\n\n" + suffix
}

function checkPrompts(prompts: unknown, maxInstances: number): string[] {
  if (!Array.isArray(prompts) || prompts.length < 1) {
    fail("At least 1 prompt required. Fix: pass one prompt per instance in `prompts`.")
  }
  if (prompts.length > maxInstances) {
    fail(`Max ${maxInstances} instances allowed, got ${prompts.length}. ` +
      `Fix: pass fewer prompts or raise max_instances in the parallel agent YAML.`)
  }
  return prompts.map((p, i) => {
    if (typeof p !== "string") fail(`Prompt ${i + 1} must be text, got ${show(p)}. Fix: pass a string.`)
    if (p.includes("\u0000")) {
      fail(`Prompt ${i + 1} contains a NUL character, which cannot be passed to opencode. ` +
        `Fix: remove the NUL character.`)
    }
    return p
  })
}

function makeRunDir(cwd: string): { runDir: string; stamp: string } {
  mkdirSync(join(cwd, "parallel"), { recursive: true })
  const base = `${Date.now()}`
  for (let n = 0; ; n++) {
    const stamp = n === 0 ? base : `${base}-${n}`
    const runDir = join(cwd, "parallel", `run-${stamp}`)
    try {
      mkdirSync(runDir)
      return { runDir, stamp }
    } catch (e: any) {
      if (e?.code !== "EEXIST") throw e
    }
  }
}

function consolidationGate(run: Run): { allowed: boolean; succeeded: number; reason: string } {
  const succeeded = run.instances.filter(i => i.status === "succeeded").length
  const min = run.config.consolidate_min_succeeded
  if (!run.instances.every(i => TERMINAL.has(i.status))) return { allowed: false, succeeded, reason: "unsettled" }
  if (run.cancelled) return { allowed: false, succeeded, reason: `cancelled: ${run.cancelled}` }
  if (!run.config.summarizer_prompt) return { allowed: false, succeeded, reason: "no summarizer_prompt" }
  if (succeeded < min) return { allowed: false, succeeded, reason: `${succeeded} succeeded, ${min} required` }
  return { allowed: true, succeeded, reason: `${succeeded} succeeded, ${min} required` }
}

async function runConsolidator(run: Run, cwd: string, logsDir: string): Promise<string> {
  const gate = consolidationGate(run)
  run.consolidator = {
    ran: false, reason: gate.reason, succeeded_instances: gate.succeeded,
    min_succeeded: run.config.consolidate_min_succeeded,
  }
  writeState(run)
  if (!gate.allowed) return ""

  // Use ABSOLUTE paths so consolidator doesn't need to search
  const summaryPaths = run.instances
    .filter(i => i.status === "succeeded")
    .map(i => join(i.dir, "summary.md"))
    .filter(p => existsSync(p))
  const listing = summaryPaths.map(p => `- ${p}`).join("\n")
  const consolidatedSummaryPath = join(run.runDir, "consolidated_summary.md")

  // Build consolidator prompt with absolute paths and explicit output location
  const consolidatorContext = `IMPORTANT CONTEXT: You are running as a consolidator subagent in non-interactive mode.

READ ONLY THESE EXACT FILES (do NOT search or glob):
${listing}

WRITE YOUR OUTPUT TO: ${consolidatedSummaryPath}

RULES:
- NEVER ask for permission or confirmation - all operations are pre-approved or pre-denied
- NEVER use glob or search for files - read the exact paths listed above
- If an operation fails, report the error and continue with alternatives

`
  // split/join, not String.replace: `$&`-style patterns in the prompt must stay literal.
  const consolidatorPrompt = consolidatorContext + run.config.summarizer_prompt.split("{summary_paths}").join(listing)
  const consolidatorModel = run.config.summarizer_model || run.config.default_model

  // HACK: Initialize git repo to stop OpenCode config traversal (same as instances)
  // Without this, OpenCode traverses up and merges parent's .opencode/, running as orchestrator
  Bun.spawnSync(["git", "init"], { cwd: run.runDir, stdout: "ignore", stderr: "ignore" })

  // Setup minimal consolidator environment (read-only, no custom tools)
  setupConsolidator(run.runDir, join(cwd, ".opencode"), run.config.summarizer_prompt)

  run.consolidator.ran = true
  writeState(run)
  try {
    const res = await runProcess(run, run.runDir, consolidatorModel, consolidatorPrompt,
      join(logsDir, "consolidator.log"), () => undefined)
    Object.assign(run.consolidator, { outcome: res.outcome, exit_code: res.exitCode })
  } catch (e) {
    Object.assign(run.consolidator, { outcome: "failed", error: String(e) })
  }
  writeState(run)

  // Read the consolidated summary from file (not stdout)
  return existsSync(consolidatedSummaryPath)
    ? readFileSync(consolidatedSummaryPath, "utf-8")
    : "[Consolidator did not produce a summary file]"
}

export default tool({
  description: "Spawn parallel subagents for a configured agent type",

  args: {
    agent: tool.schema.string().describe("Agent name (must have config in parallel_agents/)"),
    prompts: tool.schema.array(tool.schema.string()).describe("Array of prompts, one per instance"),
    models: tool.schema.array(tool.schema.string()).optional()
      .describe("Optional: model per instance (defaults to config default_model)"),
  },

  async execute(args, ctx) {
    const cwd = process.cwd()
    const agent = checkName("agent name", args.agent)

    // Load parallel agent config
    const configPath = join(cwd, ".opencode", "parallel_agents", `${agent}.yaml`)
    if (!existsSync(configPath)) {
      fail(`No parallel config found: ${configPath}. Fix: add opencode/parallel_agents/${agent}.yaml to the ` +
        `decision-pack or call the tool with a configured agent.`)
    }
    let raw: unknown
    try {
      raw = parseYaml(readFileSync(configPath, "utf-8"))
    } catch (e) {
      fail(`${configPath} is not valid YAML: ${e}. Fix: correct the YAML syntax.`)
    }
    const config = validateConfig(raw)
    if (config.name !== agent) {
      fail(`${configPath}: name ${show(config.name)} does not match the file name ${show(agent)}. ` +
        `Fix: rename the file or the name field so they match.`)
    }
    const agentPath = join(cwd, ".opencode", "agents", `${agent}.md`)
    if (!existsSync(agentPath)) {
      fail(`No agent definition found: ${agentPath}. Fix: add opencode/agents/${agent}.md to the decision-pack.`)
    }
    const frontmatter = parseAgentFrontmatter(agentPath)
    const skills = agentSkills(frontmatter)
    const prompts = checkPrompts(args.prompts, config.max_instances)
    const models = (args.models ?? []).map(checkModel)
    if (models.length > prompts.length) {
      fail(`Got ${models.length} models for ${prompts.length} prompts. Fix: pass at most one model per prompt.`)
    }

    const { runDir, stamp } = makeRunDir(cwd)
    const logsDir = join(cwd, "_opencode_logs", `${agent}-parallel-run-${stamp}`)
    mkdirSync(logsDir, { recursive: true })

    // Model priority: 1) explicit models array, 2) instance_models from config, 3) default_model
    const instanceModels = config.instance_models || []
    const run: Run = {
      agent, runDir, statePath: join(runDir, STATE_FILE), config, cancelled: null, live: new Set(),
      consolidator: { ran: false }, startedAt: now(), finishedAt: null,
      instances: prompts.map((prompt, i) => ({
        id: `instance-${i + 1}`,
        dir: join(runDir, `instance-${i + 1}`),
        logFile: join(logsDir, `instance-${i + 1}.log`), // log file starts with JSON directly (no header)
        model: models[i] || instanceModels[i] || config.default_model,
        prompt, status: STATES.initial, attempts: 0, exit_code: null, signal: null, error: null,
        history: [{ status: STATES.initial, at: now() }], proc: null,
      })),
    }
    writeState(run)

    const onAbort = () => cancel(run, "aborted")
    ctx?.abort?.addEventListener("abort", onAbort)
    let consolidatedSummary = ""
    try {
      // Set up every instance before spawning any, so a setup error never leaves processes behind.
      for (const inst of run.instances) {
        if (inst.status !== "pending") continue // cancelled by an earlier fail_fast setup error
        try {
          setupInstance(cwd, inst, agent, frontmatter, skills)
        } catch (e) {
          inst.error = String(e)
          setStatus(run, inst, "failed", "setup failed")
          if (config.failure_behavior === "fail_fast") cancel(run, `${inst.id} setup failed`)
        }
      }
      await Promise.all(run.instances.map(inst =>
        runInstance(run, inst, instancePrompt(inst.dir, inst.prompt, config.subagent_suffix_prompt))))
      // Run the consolidator only when enough instances succeeded (consolidate_min_succeeded).
      // Below that, the orchestrator reads the summaries directly.
      consolidatedSummary = await runConsolidator(run, cwd, logsDir)
    } finally {
      ctx?.abort?.removeEventListener("abort", onAbort)
      // Always settle every instance and leave no process behind, whatever went wrong above.
      for (const proc of run.live) signalTree(proc, "SIGKILL")
      for (const inst of run.instances) {
        if (inst.status === "retrying") setStatus(run, inst, "running", "settling")
        if (inst.status === "pending" || inst.status === "running") setStatus(run, inst, "failed", "run ended")
      }
      run.finishedAt = now()
      writeState(run)
    }

    // Build final output
    let finalOutput = "## Parallel Agent Results\n\n"
    finalOutput += `Ran ${run.instances.length} instances of agent: ${agent}\n`
    finalOutput += `Run state: ${run.statePath}\n\n`

    const summaries = run.instances.map(i => join(i.dir, "summary.md")).filter(p => existsSync(p))
    for (const inst of run.instances) {
      finalOutput += `### ${basename(inst.dir)}\n`
      finalOutput += `- Status: ${inst.status} (attempts: ${inst.attempts})\n`
      finalOutput += `- Exit code: ${inst.exit_code}\n`
      if (existsSync(join(inst.dir, "summary.md"))) {
        finalOutput += `- Summary: ${join(inst.dir, "summary.md")}\n`
      }
      finalOutput += "\n"
    }

    if (consolidatedSummary) {
      finalOutput += "## Consolidated Summary\n\n"
      finalOutput += consolidatedSummary + "\n\n"
      finalOutput += "---\n\n"
      finalOutput += "If you need more details, individual summaries are at:\n"
    } else {
      // No consolidator - tell orchestrator where to find summaries
      finalOutput += "## Summary Locations\n\n"
      finalOutput += `Consolidator not run (${run.consolidator.reason}). Read these summary files to compare results:\n`
    }
    for (const p of summaries) finalOutput += `- ${p}\n`

    return finalOutput
  },
})
