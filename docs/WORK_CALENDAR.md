# Work calendar

The Work pane offers two views of the same stored facts:

- **By date:** a compact week or month, followed by the selected day's agenda.
  Selecting a date does not create work. Use **New event** for a manual calendar
  event or **Schedule work** for a one-shot or recurring Routine.
  Touch-screen month cells show an item count and retain 44px date targets; the
  selected day's complete event list appears in the agenda below.
- **By work:** projects, routines and standalone works, with expandable history.
  Routine history is grouped by date; individual runs and delegated works remain
  accessible. Filters also expose items without a scheduled date.

The four attention shortcuts cover all dates. Counts represent unique root Works;
plan approvals are counted separately. A failed result may also be unread. Delivered
means the existing Work was delivered, not that PangPang independently accepted its
business outcome. A coalesced slot did not start another Work and is not a success.

High-frequency routines show schedule-slot, started-Work and coalesced counts
separately. Expanding a day reveals paginated records. **Locate in calendar** opens
the exact occurrence, including later pages, and offers a return to prior filters.
Overnight execution references point to the same Work and do not create another run.

Current project status is separate from its target date. Historical status uses
recorded status changes; missing evidence remains unknown. Future schedule entries
are previews, not queued jobs or promised completion. Calendar display dates use
Asia/Shanghai; each routine retains its own explicit execution timezone.

Changing a routine's short title or display project does not change its authority,
schedule anchor or approval. Editing its execution definition pauses future
scheduling until the new version is approved. Existing runs retain their original
authority. Creating one-shot work reuses the Routine scheduler and creates no Work
or Turn before it fires. Manual calendar events never schedule execution.

## Read model

GET /api/v1/work-calendar is an authenticated operator projection. It introduces
no durable scheduler, outcome adjudicator or approval engine. Reads use a dedicated
read-only SQLite WAL transaction, including routine definitions and owner policies
from the same revision, and close the transaction before aggregation. History scans
and JSON decoding do not hold the writer's Store lock.

Modes include calendar, roots, children, occurrences, focus, detail, and progress.
Subsequent pages carry the same snapshot; locate selects the page containing a
stable row key. Snapshots expire after 120 seconds, with up to four cached views per
service. Expiry or eviction returns 409 work_calendar_expired; the UI offers an
explicit reread instead of mixing revisions. Store updates flag the view as stale
without moving a reader out of their current history page.

Queries accept at most 63 inclusive calendar days. All real history remains
pageable. Future previews are bounded to 3,000 per routine and 10,000 per view;
preview_complete=false makes this limit explicit. The metadata projection still
scales with the complete stored domain: it is not a constant-memory query service.
Full model histories, task output and artifact bodies are excluded from the scan.

Regression coverage: tests/test_work_calendar.py,
tests/browser/calendar-unified.spec.mjs, existing routine authority/coalescing
tests, and migrated Work continuation, recovery, file-preview and i18n contracts.
