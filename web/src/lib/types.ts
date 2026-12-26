// The shapes the session screen reads, as the backend's response models define them
// (backend/src/kako/api/sessions.py, agents/shown.py, api/household.py, api/proposals.py).
// Keep the two in step.

export type Person = {
  id: string;
  display_name: string;
  role: "adult" | "child" | string;
};

export type Household = {
  id: string;
  name: string;
  currency: string;
  as_of_date: string; // YYYY-MM-DD
  waiting_goal: string | null; // the goal the date screen is about, if there is one
  people: Person[];
};

export type SessionSummary = {
  id: string;
  title: string;
  household_date: string; // YYYY-MM-DD: the household's date in the session
  started_at: string;
  ended_at: string | null;
  turns: number;
  last_at: string;
};

export type Allocation = {
  entity: string; // a stable ref, such as debt:credit-card
  name: string;
  centavos: number;
  shown: string; // ₱4,000.00
  spec: string;
};

export type Source = {
  kind:
    | "figure"
    | "fact"
    | "decision"
    | "memory"
    | "knowledge" // Meko's knowledge base
    | "conversation"
    | "calculation" // worked out by Kako's calculator
    | "history" // a value Kako held over time
    | "way" // one way to pay a bill, worked out by the engine
    | "lesson" // what somebody found out about paying at a place
    | "document" // one of Kako's own documents or the household's statements
    | string;
  ref: string;
  shown: string;
};

/** A house rule an option doesn't keep, and the household's words that set it aside, if any. */
export type BrokenRule = { words: string; said: string | null };

export type Option = {
  label: string;
  summary: string;
  what_if: string;
  recommended: boolean;
  allocations: Allocation[];
  sources: Source[];
  specialists: string[];
  recommendation_ids: string[];
  breaks?: BrokenRule[]; // absent on a turn kept before house rules
};

export type Resolution = {
  conflicts: string[];
  described: string[];
  together: string;
  splits: string[]; // "<what-if>: fits" or "<what-if>: refused"
  chosen: string | null;
  rejected: string | null;
  reason: string;
  reconciliation_ids: string[];
};

export type Flagged = { text: string; where: string };

export type SpecialistProposal = {
  specialist: string;
  what_if: string | null;
  summary: string;
};

export type Change = { proposal_id: string; kind: string; shown: string };

export type Replan = {
  since: string;
  what_changed: string[];
  why: string | null;
  because: string[];
  before_run_id: string | null;
  revisit_decision_ids: string[];
};

// A what-if that changes facts or adds items: worked out for the question, never saved.
export type FigureChange = { title: string; before: string; after: string };

export type Scenario = {
  what_if: string;
  changes: string[];
  assumptions: string[]; // values Kako assumed, not the household's
  figures: FigureChange[];
  note: string;
};

export type Calculation = {
  ref: string;
  label: string;
  formula: string;
  inputs: string[];
  result: string;
};

// The labels under a reply (backend shown.ANSWER_LABELS).
export type AnswerLabel =
  | "General information"
  | "Scenario, nothing saved"
  | "Calculated"
  | "From your documents";

export type TurnAnswer = {
  session_id: string;
  seed: string;
  reply: string;
  options: Option[];
  recommended: string | null;
  resolution: Resolution | null;
  flagged: Flagged[];
  proposals: SpecialistProposal[];
  changes: Change[];
  not_proposed: string[];
  replan: Replan | null;
  plan: { id: string; version: number; status: string } | null;
  calc_run_id: string | null;
  meko: {
    conversation_id: string | null;
    message_id: string | null;
    error: string | null;
    trace_url: string | null;
  };
  cost: {
    model_calls: number;
    input_tokens: number;
    output_tokens: number;
    usd: string;
    brief_tokens?: number | null; // the brief's size, kept on turns since Nov 25
    brief_budget?: number | null;
    attempts?: number; // over 1: picked up after it stopped (since Dec 23)
    reused_calls?: number; // finished model calls the last attempt didn't ask again
  };
  // Kept on turns since answers had a kind (Nov 25); absent on older turns.
  kind?: string | null;
  labels?: (AnswerLabel | string)[];
  sources?: Source[];
  scenarios?: Scenario[];
  calculations?: Calculation[];
  bills?: ComparedBill[]; // since Dec 23
  tries?: PlansTried[]; // since Dec 23
};

export type Step = {
  seq: number;
  agent: string;
  tool: string;
  input_summary: string;
  result_summary: string;
  outcome: "ok" | "rejected" | "error" | string;
  at: string;
};

export type KeptTurn = {
  seed: string;
  said_by: { id: string; display_name: string } | null;
  message: string;
  at: string;
  answer: TurnAnswer;
  steps: Step[];
};

export type RunningTurn = {
  seed: string;
  said_by: string | null;
  message: string;
  started_at: string;
  steps: Step[];
};

/** A turn that stopped before it was answered, and what it can go on from. */
export type StoppedTurn = {
  seed: string;
  said_by: string | null;
  message: string;
  started_at: string;
  why: string;
  finished_calls: number;
  can_finish: boolean; // not once its session has ended
};

export type SessionTurns = {
  session: SessionSummary;
  turns: KeptTurn[];
  running: RunningTurn | null;
  stopped: StoppedTurn | null;
};

export type ProposalChange = {
  subject: string;
  attribute: string;
  before: string | null;
  after: string | null;
  from_day: string | null;
  rule: string | null; // a house rule, as one sentence
};

/** What keeping a proposed house rule changes in the plan Kako proposed, worked out by code. */
export type RulePrice = {
  rows: { title: string; without: string; kept: string; better: boolean | null }[];
  words: string;
  amount_from: string; // where the rule's amount comes from
};

export type Proposal = {
  id: string;
  kind: string;
  status: "pending" | "approved" | "rejected" | "expired" | string;
  shown: string;
  change: ProposalChange | null;
  explanation: string;
  payload: Record<string, unknown>;
  from_dreaming: boolean;
  created_at: string;
  decided_by: string | null;
  decided_at: string | null;
  rejected_because: string | null; // why not, in the household's words, when they said
  evidence: {
    kind: string;
    ref: string;
    quote: string;
    said_by: string | null;
    session: { id: string; title: string; on: string } | null; // where a decision or turn was
  }[];
  written: { table: string; id: string }[];
};

// The plan screen (backend/src/kako/api/plans.py).

export type PlanSummary = {
  id: string;
  version: number;
  status: "proposed" | "accepted" | "replaced" | string;
  session_id: string;
  session_title: string;
  created_at: string;
  as_of: string; // YYYY-MM-DD: the household's date the plan is for
  recommended_option: string | null;
  options: number;
  accepted: AcceptedOption | null;
};

/** The option the household chose, and why in their own words. */
export type AcceptedOption = {
  decision_id: string;
  option: string;
  words: string;
  by: string | null;
  on: string; // YYYY-MM-DD: the day it starts
  goes_on: boolean; // they also said that what a month leaves over goes on
  changed_from: string | null; // the option they changed; null: accepted as proposed
  amounts: { entity_id: string; name: string; shown: string }[]; // their own version's, a month
};

/** Something an option can put money into, with its amounts as a person types them. */
export type ChangeThing = {
  entity_id: string;
  name: string;
  kind: "debt" | "account" | "goal" | string;
  proposed: string;
  today: string;
};

/** An option as the household is changing it: a look, nothing is saved. */
export type ChangeLook = {
  things: ChangeThing[];
  label: string | null;
  refused: string | null;
  compared: Comparison | null; // the option, then their version
  breaks: string[]; // the house rules their version doesn't keep
};

export type FigureWhy = {
  id: string;
  title: string;
  value: string;
  flag: string | null;
  formula: string; // F-DEBT-2
  formula_words: string;
  what_if: string | null; // the option's amounts, when the figure comes from its what-if
  facts: string[];
  inputs: string[]; // the figures it was built from
};

export type FactWhy = {
  id: string;
  title: string;
  value: string;
  valid_from: string;
  valid_to: string | null;
  status: string;
  source: string; // where it came from and who approved it, in words
  shared: string | null; // when it was shared with every agent in Meko
  replaced: string | null; // the value it replaced
};

export type DecisionWhy = {
  id: string;
  question: string;
  chosen: string;
  reasoning: string;
  session_title: string;
  on: string;
  status: string;
  rejected: { label: string; reason: string }[];
};

export type MemoryWhy = {
  kind: "memory" | "knowledge" | "document" | string; // document: one of Kako's own files
  source_id: string;
  quote: string | null;
  fact_id: string | null; // the fact the memory is kept for, if any
};

export type Words = { quote: string; said_by: string | null };

export type PlanAllocation = {
  recommendation_id: string;
  entity_id: string | null;
  name: string;
  area: string;
  specialist: string;
  centavos: number | null;
  shown: string;
};

export type CheckedNumber = { text: string; matched: string | null };

export type Check = {
  text: string;
  result: "pass" | "fail" | string; // fail: a number matched nothing, and it was flagged
  numbers: CheckedNumber[];
};

export type PlanOption = {
  label: string;
  recommended: boolean;
  summary: string;
  specialists: string[];
  allocations: PlanAllocation[];
  why: {
    figures: string[];
    facts: string[];
    decisions: DecisionWhy[];
    memories: MemoryWhy[];
    words: Words[];
  };
  checks: Check[];
  breaks: BrokenRule[];
};

export type Reconciliation = {
  kind: string;
  specialists: string[];
  resolution: string;
  rejected: string | null;
  attempts: number;
};

export type MekoCall = {
  tool: string;
  agent_id: string;
  ms: number | null;
  results: number | null;
  outcome: string;
  at: string;
};

export type PlanTurn = {
  session_id: string;
  seed: string | null;
  message: string | null;
  said_by: string | null;
  kept_at: string | null;
  in_meko: boolean;
  trace_url: string | null;
  meko_calls: MekoCall[];
};

export type ChangedFact = {
  label: string; // replaced, corrected, the plan's amount, new, ended, withdrawn (a lesson)
  title: string;
  before: string | null;
  after: string | null;
  from_day: string | null;
};

export type Revisit = {
  decision_id: string;
  question: string;
  chosen: string;
  session_title: string;
  decided_on: string;
  because: ChangedFact[];
};

export type PlanChanged = {
  since: string;
  since_plan: string | null;
  figures: { title: string; before: string; after: string; headline: boolean }[];
  facts: ChangedFact[];
  revisit: Revisit[];
};

export type Plan = {
  plan: PlanSummary;
  summary: string;
  options: PlanOption[];
  reconciliations: Reconciliation[];
  turn: PlanTurn;
  changed: PlanChanged | null;
  figures: Record<string, FigureWhy>;
  facts: Record<string, FactWhy>;
};

// --- The timeline and decisions screens (api/history.py) -----------------------------------

export type EventKind =
  | "start"
  | "life_event"
  | "correction"
  | "decision"
  | "change"
  | "plan"
  | "session";

/** One thing that happened, on the day it took effect. */
export type TimelineEvent = {
  kind: EventKind | string;
  on: string;
  ahead: boolean; // after the household's date: told now, true from then
  title: string;
  detail: string | null;
  source: string | null; // who told it and who approved it, in words
  changes: ChangedFact[];
  ref: string | null; // the decision, plan or session it opens
  revisit: boolean; // a decision whose facts have moved since
  by: string | null; // who approved it, or for a decision who decided
};

export type ValueState = "current" | "coming" | "past" | "corrected";

export type ValueAt = {
  id: string;
  value: string;
  valid_from: string;
  valid_to: string | null; // the first day it no longer holds
  state: ValueState | string;
  source: string;
  shared_on: string | null; // the day it was shared with every agent in Meko
  reason: string | null; // why it was corrected
};

export type AttributeHistory = {
  attribute: string;
  words: string;
  values: ValueAt[]; // newest first
};

export type Thing = {
  id: string | null; // null: the household itself
  name: string;
  kind: string; // household, income, expense, debt, account, goal
  opened_on: string | null;
  closed_on: string | null;
  attributes: AttributeHistory[];
};

export type Timeline = {
  as_of: string;
  events: TimelineEvent[]; // newest first
  things: Thing[];
};

export type DecisionOption = {
  label: string;
  chosen: boolean;
  reason: string | null; // why it wasn't chosen
  leans: string[]; // "keeps cash on hand", "pays debt off faster"
};

export type RestsOn = {
  title: string; // "Mara's salary (take-home pay a month)"
  thing: string; // "Mara's salary", or "The household" for its own rules
  kind: string; // income, expense, debt, account, goal, household
  words: string; // what the value is: "take-home pay a month"
  value: string;
  valid_from: string;
  moved: boolean; // replaced or corrected since
};

export type Decision = {
  id: string;
  question: string;
  chosen: string;
  reasoning: string;
  quote: string | null; // the household's words when they chose
  said_by: string | null;
  decided_by: string | null;
  decided_at: string | null;
  session_id: string | null; // null: chosen on the bill screen
  session_title: string;
  on: string;
  status: "active" | "revised" | "reversed" | string;
  valid_to: string | null;
  replaced_by: string | null;
  outcome: string | null;
  plan_id: string | null;
  options: DecisionOption[]; // the chosen one first
  rests_on: RestsOn[];
  revisit: ChangedFact[]; // what moved under it since; empty when nothing did
  lessons: LessonUsed[]; // the lessons it was made on; a withdrawn one is in `revisit` too
};

export type LessonUsed = { title: string; shared_by: string | null; withdrawn_on: string | null }; // null: the household's own

export type Decisions = { as_of: string; decisions: Decision[] };

// GET /api/v1/metrics (api/metrics.py): every figure worked out in the backend; decimals as strings.
export type MetricsGroup = "household" | "specialists" | "single";

export type Spread = {
  average: string;
  worst: string;
  worst_session_id: string;
  worst_seed: string;
  worst_title: string;
};

export type NumberChecks = {
  texts: number;
  passed: number;
  failed: number;
  regenerated: number;
  pass_pct: string | null;
};

export type TurnGroup = {
  group: MetricsGroup;
  turns: number;
  replayed: number;
  model_calls: Spread | null;
  tokens: Spread | null;
  cached_pct: string | null;
  cost_usd: Spread | null;
  seconds: Spread | null;
  brief_tokens: Spread | null;
  brief_turns: number;
  checks: NumberChecks;
};

export type TestSetRun = {
  architecture: string;
  mode: string;
  run_at: string;
  deployments: Record<string, string>;
  questions: number;
  answered: number;
  score_pct: string;
  checks_passed: number;
  checks_total: number;
  model_calls: number;
  tokens: number;
  cost_usd: string;
  meko_calls: number;
};

export type EffectSide = {
  run_at: string;
  mode: string;
  model_calls: number;
  cost_usd: string;
  score_pct: string;
  behaviour_pct: string;
};

export type EffectQuestion = {
  id: string;
  message: string | null;
  score_with_pct: string;
  score_without_pct: string;
  behaviour_with_pct: string;
  behaviour_without_pct: string;
  cited_with: boolean | null;
  cited_without: boolean | null;
};

/** The three tests of the habits Kako finds, each reported on its own. */
export type HabitTests = {
  finding: {
    measured: boolean;
    run_at: string | null;
    mode: string | null;
    passed: boolean | null;
    runs: number | null;
    found: number | null;
    habits: number | null;
    found_pct: string | null;
    false: number | null;
    traps: number | null;
    error: string | null;
  };
  next_choices: {
    measured: boolean;
    run_at: string | null;
    mode: string | null;
    households: number | null;
    runs: number | null;
    arms: NextArm[];
    error: string | null;
  };
  session: {
    measured: boolean;
    session: string | null;
    message: string | null;
    differs: boolean | null;
    with_side: SessionSide | null;
    without_side: SessionSide | null;
    error: string | null;
  };
};

/** One way of advising the made-up families, and the plans they still had to correct. */
export type FamilyWay = {
  way: "nothing" | "changes" | "rules" | "both";
  plans: number;
  corrected: number;
  corrected_pct: string;
  by_month: number[];
  read_tokens: number;
};

export type FamiliesTest = {
  measured: boolean;
  run_at: string | null;
  mode: string | null;
  passed: boolean | null;
  families: number | null;
  ways: FamilyWay[];
  rules_asked: number | null;
  wrong_asks: number | null;
  error: string | null;
};

export type NextArm = {
  arm: "nothing" | "choices" | "habit";
  asked: number;
  matched: number;
  match_pct: string;
  applies_asked: number;
  applies_matched: number;
  read_tokens: number;
};

export type SessionSide = {
  recommended: string | null;
  moves: string[];
  cites_habit: boolean;
  reply: string;
  run_at: string;
};

export type Metrics = {
  measured_at: string;
  brief_budget: number;
  turns: TurnGroup[];
  test_set: { specialists: TestSetRun | null; single: TestSetRun | null; error: string | null };
  habits: HabitTests;
  families: FamiliesTest;
  families_again: FamiliesTest;
  preference: {
    measured: boolean;
    preference: string | null;
    with_side: EffectSide | null;
    without_side: EffectSide | null;
    questions: EffectQuestion[];
    error: string | null;
  };
  dreaming: {
    runs_done: number;
    runs_failed: number;
    runs_waiting: number;
    proposals: number;
    eval_at: string | null;
    eval_mode: string | null;
    expected: number | null;
    found: number | null;
    score_pct: string | null;
    wrong: number | null;
    unquoted: number | null;
    passed: boolean | null;
    error: string | null;
  };
  gaps: {
    total: number;
    by_status: Record<string, number>;
    replayed: number;
    improved: number;
    gaps: {
      query: string;
      band_before: string;
      score_before: string;
      status: string;
      verify_outcome: string | null;
      score_after: string | null;
    }[];
  };
  meko_calls: {
    target: "local" | "cloud";
    allowances: {
      name: string;
      tools: string[];
      free: number;
      local_used: number;
      cloud_used: number;
      cloud_ceiling: number;
      cloud_left: number;
    }[];
  };
};

// GET /api/v1/metrics/meko: Meko's own datapack_metrics, read live.
export type DatapackMetrics = {
  target: "local" | "cloud";
  datapack_id: string | null;
  datapack_name: string | null;
  days: number;
  searches: number;
  context_tokens: number;
  knowledge: { count: number; tokens: number };
  memories: { count: number; tokens: number };
  conversations: { count: number; tokens: number };
  tokens_sent: number | null;
  tokens_saved: number | null;
  saved_pct: number | null;
  relevance_high: number | null;
  relevance_mid: number | null;
  relevance_low: number | null;
  relevant_pct: number | null;
  brief_tokens: string | null;
  brief_pct_of_context: string | null;
};

// GET /api/v1/money: where the household's money stands on its date (api/money.py).
export type MoneyTile = { label: string; value: string; negative: boolean };

export type SplitPart = {
  key: "needs" | "wants" | "debt" | "savings" | "unplanned";
  label: string;
  amount: number; // centavos, for the chart
  text: string;
  share: string;
};

export type PlanLineKind = "in" | "need" | "want" | "debt" | "savings";

export type PlanLine = {
  kind: PlanLineKind;
  name: string;
  amount: string | null;
  left: string | null;
  fill: number; // what is left after it, as a share of the pay
  change: string | null; // "was ₱4,000.00", "new"
};

export type PlanVersion = {
  label: string;
  on: string;
  lines: PlanLine[];
  unplanned: string | null;
};

export type ScheduleRow = {
  month: number;
  on: string;
  owed: string;
  interest: string;
  payment: string;
  principal: string;
  left: string;
  fill: number; // what is left as a share of today's balance
  rolled_in: string | null;
  rolled_from: string | null;
};

export type MoneyDebt = {
  id: string;
  name: string;
  order: number | null;
  balance: string;
  since: string | null;
  rate: string | null;
  minimum: string | null;
  extra: string | null;
  paying: string | null;
  payoff_on: string | null;
  payoff_in: string | null;
  interest_left: string | null;
  why_not: string | null;
  rows: ScheduleRow[];
  paid_total: string | null;
  interest_total: string | null;
  principal_total: string | null;
};

export type Holding = { name: string; kind: string; amount: string | null; since: string | null };

export type MoneyMilestone = {
  kind: "emergency_fund" | "debt_paid" | "goal_reached";
  on: string;
  within: string;
  name: string;
  on_track: boolean | null;
};

export type MoneyMoment = {
  kind: "thirteenth_month" | "ahead";
  on: string;
  month_only: boolean;
  title: string;
  value: string;
};

export type Money = {
  as_of: string;
  tiles: MoneyTile[];
  split: { total: string; parts: SplitPart[]; over: string | null } | null;
  plan: PlanVersion;
  before: PlanVersion | null;
  debts: MoneyDebt[];
  standing: {
    owns: Holding[];
    owes: Holding[];
    owned: string | null;
    owed: string | null;
    net: string | null;
    negative: boolean;
  };
  milestones: MoneyMilestone[];
  all_done: string | null; // when all of it is, once what a month leaves over goes on
  moments: MoneyMoment[];
  decisions: {
    id: string;
    question: string;
    chosen: string;
    on: string;
    session_title: string;
    revisit: number;
  }[];
};

// --- Before and after a plan's options (api/plans.py, GET /plans/{id}/compare) -------------------

export type Direction = "better" | "worse" | "same" | "none";

export type CompareCell = {
  value: string; // "Aug 15, 2030", "₱111,635.47", "never"
  note: string | null; // "in 47 months", or why there is no value
  change: string | null; // against today's plan: "38 months sooner", "₱99,175.37 less"
  direction: Direction;
};

export type CompareRow = {
  key: string;
  kind:
    | "debt_paid"
    | "debt_interest"
    | "interest_total"
    | "emergency_fund"
    | "goal_reached"
    | "unplanned";
  label: string;
  on_card: boolean;
  before: CompareCell;
  options: CompareCell[]; // in the order of the plan's options
};

export type CompareMonthRow = {
  month: number;
  on: string;
  payment: string;
  interest: string;
  principal: string;
  left: string;
  fill: number;
  before_left: string | null;
  before_fill: number | null;
  rolled_in: string | null;
  rolled_from: string | null;
};

export type CompareDebt = {
  name: string;
  paid_off: string | null;
  change: string | null;
  direction: Direction;
  rows: CompareMonthRow[];
  paid_total: string;
  interest_total: string;
  principal_total: string;
  closing: string;
  before_closing: string | null;
};

export type CompareFund = {
  name: string;
  target: string;
  reached_on: string;
  closing: string;
  before_closing: string;
  rows: { month: number; on: string; added: string; balance: string; to_go: string | null; fill: number }[];
};

export type Comparison = {
  plan_id: string;
  as_of: string;
  baseline: string; // today's plan in words
  each_month: string; // what today's plan puts in each month: "the minimums only"
  options: { label: string; each_month: string }[];
  rows: CompareRow[];
  months: { label: string; debts: CompareDebt[]; fund: CompareFund | null }[];
};

// --- The date screen (GET /api/v1/date; backend/src/kako/api/goal_date.py) ------------------------

export type When = {
  on: string | null; // the day the goal is reached; null: why_not says why
  within: string | null; // "in 13 months"
  why_not: string | null;
};

export type GoalNeed = {
  kind: "debts" | "fund" | "saved" | "after";
  title: string;
  on: string | null;
  held: boolean; // already
  note: string | null; // why the debts are gone sooner than the money screen says
};

export type LearnedLine = {
  name: string;
  told: string;
  average: string;
  without: string | null; // the day if only this one stayed as told
  later: number; // months it moves the day on its own
};

export type LearnedDate = {
  when: When;
  later: number; // months later than at the numbers Kako has; below 0: sooner
  lines: LearnedLine[];
  waiting: number; // proposals that wait for a yes
  kept: number; // the household turned them down
};

export type GoalMove = {
  on: string;
  when: When;
  moved: number | null; // months since the look before; null: the first, or one had no day
  causes: { title: string; detail: string; moved: number }[];
};

export type RoadPoint = {
  on: string;
  owed: number; // centavos, for the chart
  saved: number;
  owed_text: string;
  saved_text: string;
};

export type GoalDate = {
  as_of: string;
  name: string;
  when: When;
  target: string | null;
  on_time: boolean | null; // null: no target, or no day
  late: string | null; // how long after the target: "9 days", "4 months"
  needs: GoalNeed[];
  learned: LearnedDate | null;
  range: { better: When; worse: When; months: number } | null;
  takes: { amount: string | null; learned: boolean }[];
  moves: GoalMove[]; // oldest first
  road: { behind: RoadPoint[]; ahead: RoadPoint[]; first: RoadPoint[] };
};

// --- Every plan tried (GET /api/v1/every-plan; backend/src/kako/api/tried.py) --------------------

/** One way a month can go wrong, tried in every month: whether the savings run out in each. */
export type PlanStrip = { title: string; short: boolean[] };

export type TriedPlan = {
  title: string; // "Your plan today", "The steadiest"
  plan: string | null; // null: the household's own
  how: string | null;
  on: string | null;
  why_not: string | null;
  interest: string;
  short: number;
  latest: string | null;
  beside: string | null; // against today's plan
  strips: PlanStrip[];
};

/** The plans that come out the same: one place on the chart. */
export type PlanSpot = {
  plans: number;
  plan: string; // the one with the least to remember
  on: string;
  interest: number; // centavos, for the chart
  interest_text: string;
  short: number;
  today: boolean;
  picked: string | null;
};

export type EveryPlan = {
  as_of: string;
  plans: number;
  bad: number; // bad months tried
  bill: string;
  pay: string | null;
  without: number;
  words: string;
  days: string;
  beaten: string;
  beaten_by: number;
  months: string[]; // the day each month tried starts
  shown: TriedPlan[];
  spots: PlanSpot[];
};

// A plan's options beside every plan tried (backend/src/kako/api/plans.py, GET /plans/{id}/tried).

/** How a plan comes out, and how many of the plans tried are better on every count. */
export type TriedOutcome = {
  on: string | null; // the day everything is paid and filled, or the goal that waits is reached
  why_not: string | null;
  interest: string;
  short: number;
  beaten_by: number;
};

export type TriedOption = {
  label: string;
  said: TriedOutcome; // as Kako proposed it
  goes_on: TriedOutcome | null; // with what a month leaves over going on; null: they already said so
  idle: string | null;
  gain: string | null; // what that changes; null: it isn't better on every count
  beaten: string;
};

export type OptionsTried = {
  as_of: string;
  plans: number;
  bad: number;
  words: string;
  today: TriedOutcome;
  options: TriedOption[];
};

// The bill screen (backend/src/kako/api/bill.py).

/** Terms as a person types them, read by the backend. */
export type TypedTerms = { down: string; months: string; monthly: string; kept: string };

export type BillAsked = {
  amount: string;
  on: string | null; // null: the household's date
  place: string;
  kind: BillKind;
  offers: (TypedTerms & { name: string })[];
};

export type BillKind = "hospital" | "school" | "utility" | "rent" | "other";

/** `id` is null for a lesson somebody shared that this household doesn't keep yet. */
export type LessonMark = { id: string | null; ask_for: string; state: string; went: string };

export type BillWay = {
  name: string;
  terms: string; // in words
  now: string;
  payment: string | null; // a month; null: nothing after today
  months: string | null;
  cost: string; // over the bill itself
  free: boolean;
  when: When;
  later: number | null; // months after the day with no bill
  doable: boolean; // the savings don't run out on the way
  cheapest: boolean;
  soonest: boolean;
  lesson: LessonMark | null; // the lesson that says to ask for it
};

export type BillScreen = {
  on: string;
  amount: string;
  goal: string | null;
  target: string | null;
  without: When | null; // with no bill
  ways: BillWay[];
  apart: string | null;
  first: string | null; // said when the goal is reached before the bill
};

/** A bill an answer compared, and how it was asked, as the bill screen's form takes it. */
export type ComparedBill = { ref: string; asked: BillAsked; screen: BillScreen };

/** A plan an answer had to choose from: today's, a split it worked out, or a plain one. */
export type PlanTried = {
  title: string;
  plan: string | null; // null: the household's own, or a split
  how: string | null;
  on: string | null;
  why_not: string | null;
  interest: string;
  short: number;
  beside: string | null; // against today's plan; null: it is today's
};

/** Every plan tried in a turn, and the few its answer was given. */
export type PlansTried = {
  ref: string;
  goal: string | null;
  words: string;
  beaten: string;
  bad: number;
  bill: string;
  without: number;
  rows: PlanTried[];
};

// The lessons (backend/src/kako/api/lessons.py).

export type Relied = {
  kind: "plan" | "decision" | string;
  id: string;
  words: string;
  on: string;
  status: string;
};

export type Lesson = {
  id: string;
  ref: string;
  title: string;
  place: string;
  kind: BillKind;
  ask_for: string;
  terms: string; // in words
  learned_on: string;
  own: boolean;
  shared_by: string;
  state: string;
  went: string;
  withdrawn_on: string | null;
  tested: boolean | null; // better than the way a real bill was paid; null: not tried
  offer: "pending" | "approved" | "rejected" | "expired" | string | null; // to share it
  shared: boolean;
  events: { kind: string; on: string; words: string }[];
  relied: Relied[];
};

export type Lessons = { sharing: boolean; lessons: Lesson[] };

export type FoundLesson = {
  ref: string;
  title: string;
  ask_for: string;
  terms: string;
  shared_by: string;
  standing: string;
  kept: boolean;
  version: string; // sent back to keep it: what the adult read, not what stands there since
};

export type TriedWay = { terms: string; cost: string; when: When };

export type TriedLesson = {
  words: string;
  passed: boolean;
  paid: TriedWay;
  lesson: TriedWay;
  offered: boolean; // an offer to share it waits on the Noticed screen
};

export type CheckedLessons = {
  ended: { title: string; shared_by: string; relied: Relied[] }[];
  waiting: number;
  problems: string[];
};
