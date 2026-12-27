# Invoice Hub Design Baseline v1.0

This document is the product UI source of truth for the desktop application.
Implementation convenience, legacy test structure, or individual page preferences must not override it.

> v0.1.6 mobile-upload and compact-layout amendments are frozen in
> [`docs/design/2026-08-22-v0.1.6-interaction-freeze.md`](design/2026-08-22-v0.1.6-interaction-freeze.md).
> For the surfaces explicitly covered there, that addendum supersedes the
> corresponding historical v1.0 interaction details without rewriting this
> baseline.

## Product character

Invoice Hub is an **quiet, trustworthy, compact personal reimbursement workspace**.
It is not an enterprise expense-management console and not a technical admin dashboard.

The interface must be:

- task-first;
- information-cohesive;
- progressively disclosed;
- local-first and honest about state;
- visually restrained;
- consistent without forcing every task into the same layout.

## Information ownership

| Surface | Responsibility |
| --- | --- |
| Page Header | Page name, purpose, page-level action |
| Summary | Page-level actionable metrics only |
| List | Entity identity, one primary state, minimal metadata |
| Detail Header | Current entity and primary state |
| Detail Body | Complete values grouped by responsibility |
| Action Footer | Actions for the current entity |
| Dialog | One editing or credential task |
| Inline status / toast | Result of an operation |
| Log drawer | Technical diagnostics only |

The same information must not be repeated across Summary, List, Header and Detail.

## Global visual contract

### Semantic colors

- page background: `#F7F8FA`
- surface: `#FFFFFF`
- selected surface: `#EFF6FF`
- subtle border: `#E5E7EB`
- primary text: `#182230`
- secondary text: `#667085`
- accent: `#2563EB`
- success: `#16803C`
- warning: `#B54708`
- danger: `#B42318`

Pages must use semantic roles rather than inventing new colors.

### Type

- Page title: 22px / 600
- Page hint: 13px / 400
- Section title: 14px / 600
- Body and buttons: 13px
- Field label and meta: 12px

Do not solve clipping by shrinking body text below the baseline.

### Geometry

- base grid: 4px
- page margin: 24px
- header-to-content gap: 20px
- section gap: 16px
- internal gap: 8–12px
- controls: 34px high
- field rows: approximately 36px
- primary surface radius: 8px
- control radius: 6px
- one visible border layer per information surface

Content height follows content. Large empty cards are prohibited.
Desktop primary buttons use content width, not full-page width.

### Actions and statuses

- One visual primary action per decision group. Use the primary fill and
  typography to communicate priority, not an extra-wide button.
- Peer actions in the same decision row share the same height and equal width
  when their labels are of comparable length. Equal two-character choices such
  as 通过 / 忽略 / 异常 must read as one balanced group.
- Standalone actions use their content width. A vertically stacked action
  column or a single primary call-to-action inside a narrow card may span that
  column, but a secondary shortcut must not stretch across an entire card.
- Status text is plain language reinforced by semantic color. Do not prepend
  decorative punctuation such as `!`, `×`, `✓` or `●` to a status badge or
  label; use a real icon slot only when the icon has its own functional or
  accessible meaning.
- A bordered or filled chip is an interactive affordance. Configuration values
  such as an account's scan range must open the owning editor when clicked;
  read-only metadata must not borrow a button-like treatment.
- Badge columns reserve enough width for the longest supported label after
  internal padding at every supported DPI. Never solve clipping by reducing
  text below the type baseline.
- A compact status badge keeps its intrinsic height inside a taller row. Never
  stretch a read-only badge vertically until it resembles an outlined button.
- Each user action has one canonical visible control. Compatibility aliases may
  remain in code, but they must update that same control rather than expose a
  second button with the same effect.
- In a zero-work state, onboarding owns the single primary emphasis. A header
  link to the empty destination stays available as a secondary action.

### Modern surface expression

- Page onboarding explains one task in a calm hierarchy: a short title, concise
  benefit, quiet metadata and one prominent primary action. Do not present a
  wall of dense explanatory lines followed by a vertical stack of buttons.
- Task dialogs use the shared desktop shell: page-colored backdrop, one clear
  title and concise hint, white rounded surfaces for forms and data, and a
  footer with secondary actions before the single primary action.
- Dialog data lists are presentation tables, not spreadsheet grids. Use no
  vertical grid lines, comfortable row height, strong-enough card borders,
  soft blue row selection and a dedicated empty-state panel instead of an
  unexplained blank table. Destructive choices retain the outlined danger
  treatment; non-destructive confirmation is the primary decision.
- Status panels inside dialogs are short callouts with a tinted semantic
  surface. Long reports use a quiet inset reader surface, not another form
  field. Pending-work dialogs group causes into scannable cards with badges.
- Dynamic dialog properties are applied to the complete widget tree before
  first paint. Repolish existing descendants after assigning the shared
  `dialogStyle`, so styles created before the property are not left behind.

### Interaction controls

- Date filters expose a calendar-backed inclusive start/end range for custom
  periods and one shared definition of "last 30 days" (29 days back through
  today). The active preset has a visible selected state; hand-editing a date
  clears it. Input dates are canonical `YYYY-MM-DD`, never compact ISO forms.
- Range validation stays next to the fields. Malformed or inverted amounts and
  dates keep the popup open with an inline correction message and never become
  an active header filter or empty-result excuse.
- Multi-value filters keep their checkbox list, search, and select-all control
  in sync with visible rows. Select-all is tri-state; on a search result it
  changes only the visible matches, never hidden values.
- Keyboard help follows the active surface. Review-only keys (approve, ignore,
  error, search, full-screen preview) must not act on hidden review widgets
  from another page. Continuous review advertises and dispatches the same
  guarded current-invoice shortcuts as the normal review workspace.
- The launch-visible page is never painted in a pre-migration state. Keep the
  splash covering construction, apply the canonical stylesheet and complete
  review/HCI layout passes, load the initial page, and settle selection and
  responsive geometry before revealing the window. Hidden business pages stay
  lazy, but the first visible frame must match the settled review workspace:
  no colored legacy status outlines, empty-table placeholder for existing
  records, clipped headers, or transient empty-preview controls.
- The same first-frame rule applies to every later first visit. A lazy page is
  materialized and settled (baseline, HCI/closure, log mount and responsive
  layout) before the navigation call exposes it; the preparation placeholder
  covers the work. A page already built by idle warmup must still receive its
  first-show reflow, and must defer hidden refreshes until actually visible.
  Do not warm expensive Settings work off-screen without user feedback.
- Background completion notices never raise dialogs on a hidden startup window
  or over a modal the user opened; persist the result and show it at the next
  quiet visible turn.
- Theme switching is a complete state transition, not a one-way skin. Saved
  light stylesheets include canonical replacements and later appended widget
  rules, and repeated dark/light cycles keep both surfaces current. Provider
  icons installed in buttons, actions, lists, and table items are recolored at
  switch time instead of retaining the old palette until restart.
- Long-lived workflow state belongs to the window, not a lazily built page.
  Email-scan stage/result presentation must be installed before any scan can
  start and hydrated when Imports finally appears, so an early finish is not
  reset to idle or a running scan to “connecting”.
- Coalescing refresh guards use a trailing edge: calls arriving during an
  active refresh collapse into one rerun after release, while shutdown and
  object destruction cancel pending work instead of dropping visible updates.

### Review protocol

Inspecting only the changed component or an empty first-run page is not enough.

1. Enumerate each page across empty, populated, in-progress, completed,
   failed/cancelled, and compact-width states that the page can actually show.
2. Render native, settled screenshots and inspect every visible control. Wait
   for asynchronous previews and layout repaints before judging geometry.
3. Compare every control with its visible peers: size versus content, height,
   semantic variant, single-primary hierarchy, and duplicate effects.
4. Exercise apparent affordances. A pointer, hover state, colored chip, or
   button-like outline creates a click contract; keyboard and test paths must
   prove that the same action works from the owning context.
5. Turn each finding into a geometry, hierarchy, or interaction assertion so
   the existing suite could not have passed with that state broken.

## Page archetypes

- **Dashboard**: centered, maximum width 1360px.
- **Workspace**: fills available width and height; reserved for invoice review.
- **Task Flow**: centered, maximum width 1440px; source / task / result responsibility columns.
- **Settings**: centered, maximum width 1120px; secondary navigation 168px.

## Golden Page: Settings → Mailbox Accounts

The mailbox page is the reference page for the rest of Settings.

### Geometry

- Settings maximum width: 1120px
- secondary navigation: 168px
- account list: 280px
- detail: minimum 560px, maximum 760px
- column gap: 16px
- account row: 64–72px, target 68px
- field-label column: 104px
- action footer: 52px

### Structure

```text
Page header
Settings navigation | Mailbox page
                    | Page title + add account
                    | Account list | one detail surface
                    |              | entity header + state
                    |              | basic information
                    |              | connection and credentials
                    |              | scan rules
                    |              | recent activity
                    |              | contextual action footer
```

The detail area uses one outer surface. Sections use headings, field rows and dividers; nested cards are prohibited.

### Account list

Each row has two lines:

1. name with at most two compact badges;
2. masked email address.

Long values use elide plus tooltip. Badges must never squeeze the address line.

### Contextual actions

| State | Visible actions |
| --- | --- |
| Normal | Scan now (primary), test, edit, More |
| Missing credential | Add authorization code (primary), edit, More |
| Disabled | Enable account (primary), edit, More |

Normal accounts do not show “补授权码”; “更新授权码” belongs in More.
Only one visual primary action is allowed.

### Empty state

When no account exists, do not show an empty list beside an empty detail panel.
Show one compact Empty State with the primary action “添加邮箱账号”.

## High-DPI contract

At 100%, 125% and 150%:

- button text is complete;
- badges do not clip or wrap;
- navigation collapse leaves no text residue;
- field labels do not wrap unexpectedly at normal desktop widths;
- long names, emails, paths and models elide with a tooltip when they are single-line values;
- explanatory values may wrap and grow vertically rather than clip;
- when the logical width is genuinely constrained, Settings list/detail regions may stack and action footers may reflow instead of forcing a clipped one-line layout;
- no responsive mode may solve the problem by overlapping controls or shrinking text below the baseline.

The original one-line footer remains the preferred normal-desktop layout; the
v0.1.6 compact amendment explicitly allows reflow where Windows scaling or a
narrow logical viewport would otherwise clip content.

## Implementation order

1. Freeze Mailbox Accounts as the Golden Page.
2. Migrate AI configuration.
3. Migrate runtime, privacy, data/backup and About.
4. Migrate Import Center, reimbursement/export and Dashboard.
5. Review Workspace is optimized last as a separate dense archetype.

A later phase must not begin until the previous phase has real Windows screenshots and manual review.

## Prohibited patterns

- adding a new universal card for every problem;
- hiding an entire obsolete UI tree instead of deleting it;
- claiming visual completion from object-existence tests;
- full-width desktop actions without a narrow-container reason;
- emoji or colored Unicode as production icons;
- page-specific arbitrary colors, margins or radii;
- repeating the same status or value in multiple surfaces;
- exposing technical fields before the user asks for advanced details;
- using large empty cards to simulate whitespace;
- changing multiple page archetypes in one visual iteration.
