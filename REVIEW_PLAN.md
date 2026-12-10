# Review: notes, review states and roles

"Review and roles" is one of the gaps the comparison with 34 other editors
leaves: OOONA, Happy Scribe, CaptionHub and Amara have comments, approval
and roles. Subtitld has live co-editing (signed-in users, no roles), an
editors' chat that can point at a subtitle, and a quality check with
presets, Fix and Fix all. This adds what turns those into a translator →
reviewer workflow: notes on subtitles, a review state for each, and roles
in a shared project.

Decided with the user (2026-12-10): a thread of notes per subtitle;
review states per track; roles owner / editor / reviewer / viewer with
subtitld.cc as the authority; a Review panel of its own; notes stored as
child elements in the project file; QC problems stay live, not notes;
chat and notes both kept; app first, roles second.

## What the user gets

- **Notes.** Select a subtitle and add a note (button in the Review panel,
  the subtitle's context menu in the list and the timeline, a shortcut).
  Select words in the editor first and the note quotes them. Notes can be
  answered (one level of replies), resolved and reopened. A note is about
  the original or one translation (the track shown when it was written).
  You edit and delete only your own notes; anyone resolves.
- **Review states.** Each subtitle, per track, is *not reviewed*, *to
  review*, *changes asked* or *approved*, with who set it and when. A
  subtitle whose text changed after it was approved shows as *to review*
  again ("edited since approved"), whoever changed it.
- **Review panel** (a left-panel tab beside Quality check): the track
  picker, progress ("312 of 540 approved · 4 changes asked · 7 open
  notes"), a filter (open notes / changes asked / not approved / all), the
  list of subtitles with notes or states in time order, each thread with
  reply, resolve and the state buttons. Picking a row goes to the subtitle.
- **In the subtitles list:** a state bar on the row's edge in the state's
  colour, a note badge with the count of open notes; the list's filter gets
  the review filters.
- **In the timeline:** a small note mark on subtitles with open notes, the
  state as a thin line under the block (approved / changes asked / to
  review); hovering the mark shows the first note.
- **Keyboard:** next / previous open note, next subtitle not approved,
  approve and go to the next, ask for changes (opens the note box). All in
  the keyboard settings, rebindable.
- **Quality check:** a problem's row gets "Note this", which writes the
  problem as a note on its subtitle. Approving a subtitle with problems
  asks first; a project setting, "Approve only when the check passes"
  (off by default), makes it refuse.
- **Chat:** a message that points at a subtitle gets "Make a note of
  this".
- **Documents:** a *Review report* (subtitle, time, text, state, notes
  with authors and times; open notes only or all) as TXT, CSV, DOCX, ODT,
  PDF; the dialogue list's Notes column, empty today, gets the open notes
  when asked.
- **Other formats:** an export option, off by default, writes notes as
  ASS Comment lines, WebVTT NOTE blocks and TTML `ttm:desc`. Reading ASS
  Comment lines and WebVTT NOTE blocks makes them notes (dropped today).
- **Roles in a shared project** (second step): the owner gives each
  member a role on subtitld.cc and in the app's sharing panel. Editors
  edit and mark subtitles *to review*; reviewers write notes and set every
  state but do not change text or times; viewers watch and chat. The owner
  does everything. Not shared: no roles, you do everything.

## Data model (modules/review.py, Qt-free)

On a subtitle (any kind; the panel lists subtitles, marks are left out):

    'notes': {note_id: {
        'author': 'maria', 'author_name': 'Maria Souza',
        'at': '2026-12-10T14:05:40Z', 'text': '"Jamais" is closer...',
        'track': 'pt-br',            # absent: the original
        'reply_to': 'Xk3pQ9aZ2bT0',  # absent: starts a thread
        'quote': 'nunca', 'quote_start': 4, 'quote_end': 9,   # optional
        'resolved': True, 'resolved_by': 'maria', 'resolved_at': '...',
        'edited_at': '...'}}
    'review': {track: {
        'state': 'review' | 'changes' | 'approved',
        'by': 'maria', 'by_name': 'Maria Souza', 'at': '...',
        'text_hash': '3f9c0a1b2d4e'}}   # track '' is the original

- Note IDs: 12 characters of `[A-Za-z0-9_-]` (as chat message IDs).
- Times: UTC, ISO 8601, to the second.
- Author: the subtitld.cc handle and name when signed in
  (`subtitldcc_service.account()`); otherwise a local name,
  `CONFIG['review']['author_name']`, defaulting to the system user's name,
  with the handle empty. Ownership of a note ("your own") is the handle
  when there is one, else the local name.
- `text_hash`: the first 12 hex digits of the SHA-1 of the track's text
  (`text_of`, markup included) when the state was set. The effective state
  (`review.state_of(cue, track)`) is *to review* when the state is
  approved and the hash no longer matches. Nothing has to watch every edit
  path, and it holds for a collaborator's edits and for undo.
- Quote offsets are characters in the track's text when the note was
  written; if the quoted words are no longer there, the quote shows struck
  through and the note stays.
- Helpers: `add_note`, `reply`, `edit_note`, `delete_note`, `resolve`,
  `set_state`, `state_of`, `threads(cue, track)`, `open_notes(segments,
  track)`, `progress(segments, track)`, `next_open(segments, after, track)`.
  Every change goes through `subtitles.py` / `history.history_append()` so
  it is one undo step and, shared, one batch.
- Splitting a subtitle keeps its notes and states on the first part;
  merging two joins their notes and keeps the lower state (changes < to
  review < approved). Deleting a subtitle deletes its notes (undo brings
  them back).

## In the project file (USFX)

On the `<subtitle>` of the original's block (translations' blocks repeat
the subtitles and are matched by time; they carry no ID and no extras):

    <subtitle start="…" stop="…" subtitldcc:id="9f3a1c0e7b2d4a61"
              subtitldcc:review='{"":{"state":"approved","by":"maria",…},"pt-br":{…}}'>
      <text speaker="Ana">I never said that.</text>
      <subtitldcc:note id="Xk3pQ9aZ2bT0" track="pt-br" author="maria"
                       author-name="Maria Souza" at="2026-12-10T14:05:40Z"
                       quote="nunca" quote-start="4" quote-end="9">"Jamais" is closer to the tone here.</subtitldcc:note>
      <subtitldcc:note id="b7Rt2LmQ0wPz" reply-to="Xk3pQ9aZ2bT0" author="joao"
                       author-name="João Lima" at="…" resolved="true"
                       resolved-by="maria" resolved-at="…">Changed it.</subtitldcc:note>
    </subtitle>

- The state is one JSON attribute, like `title-settings`; notes are child
  elements, readable in the file and with clean diffs. Written only when
  present, so projects without review are byte-for-byte unchanged.
- The reader skips `subtitldcc:note` when it gathers a subtitle's `<text>`
  elements and reads it into `'notes'`; a note with a bad or missing ID gets
  a new one, a reply whose thread is gone becomes a thread.
- Project setting in `<metadata>`, like `<subtitldcc:quality>`:
  `<subtitldcc:review-settings>{"approve_needs_check":false}</subtitldcc:review-settings>`.
- Check that other USF readers in the corpus (tests/corpus) ignore the
  namespaced child; the round trip test covers notes, replies, quotes,
  states per track and the setting.
- Roles are not in the file: they are the shared document's on subtitld.cc.

## Co-editing

- `notes` and `review` join `SPLIT_FIELDS` in docops, so each note and each
  track's state is its own change (`notes.<id>`, `review.pt-br`): two
  people writing notes at once never overwrite each other. The journal's
  diff already splits these fields.
- docops is subtitld.cc's (packages/collab), copied into the app. A server
  with the old docops would store `notes.<id>` as a field of that name and
  drift from the apps, so: the server says what it can in `welcome`
  (`"features": ["review"]`), and the app writes notes and states in a
  shared project only when the server says so (otherwise the Review panel
  explains that the server needs updating; solo projects are unaffected).
  The server change ships before the app release.
- Conflicts: a note is replaced whole by its last writer; the conflict list
  (`collab_sync.CONFLICT_FIELDS`) does not include notes or states.

## Roles (second step; subtitld.cc and the VPS, asked before)

- `CollabMember.role`: `editor` (default, today's behaviour), `reviewer`,
  `viewer`; the owner (and owners of the owning group) is `owner`.
  Migration sets every existing member to `editor`.
- `collab/access.py`: `role_of(user, doc)`; `consumers._accept` checks each
  op of a batch with a shared rule in docops, `docops.allowed(role, op,
  document, user)`, so the app greys out the same things:
  - viewer: nothing;
  - reviewer: `notes.*`, `review.*` only;
  - editor: everything but setting a state other than `review`;
  - owner: everything;
  - for everyone, a note's text is changed or deleted only by its author
    (resolve fields excepted), and a note or state's `author`/`by` must be
    the sender: the server checks against the signed-in user.
  A batch with a change the role does not allow is refused whole, with a
  reason; the app drops it and lists it (as refused batches are today).
- `welcome` carries the person's role; a role changed while connected is
  sent to them (`collab_access`, already sent on sharing changes) and the
  app updates its controls.
- Offline: the app keeps the last role it was told and hides what that
  role cannot do; anything the server refuses later is dropped and listed.
- Sharing UI: role picker per member on subtitld.cc's sharing page and in
  the app's sharing panel (interface/subtitldcc_live.py); the members list
  shows roles.
- Tests: tests/test_collab*.py on the server for every role × op, and the
  app's collab tests with a simulated reviewer.

## Milestones

Step 1, app (one PR, plus the small docops change on subtitld.cc):

1. **Model and file.** modules/review.py, USFX read/write, split/merge/
   delete behaviour, tests.
2. **Sync.** docops `SPLIT_FIELDS` + `features` in `welcome` (subtitld.cc
   PR, asked first; draft before production), copied into the app; the
   app's gate; collab tests with two simulated collaborators.
3. **Review panel.** Track picker, progress, filter, threads, reply,
   resolve, states; note box with quote from the editor's selection.
4. **List, timeline, keys.** State bar and badge in the list, review
   filters, timeline marks and hover, context menus, shortcuts.
5. **Quality check and chat.** "Note this", approve check and the project
   setting; "Make a note of this" in the chat.
6. **Documents.** Review report in all document formats; Notes column of
   the dialogue list.
7. **Other formats.** Export option for ASS / WebVTT / TTML; ASS Comment
   and WebVTT NOTE read as notes; corpus tests.
8. **Strings and checks.** All 17 locales; the GUI checked on the real
   Wayland session (two app instances co-editing on draft for step 2).

Step 2, roles (subtitld.cc + app, asked before touching the site or VPS):

9. Server: role field, migration, `docops.allowed`, `_accept` check,
   `welcome` role, sharing page; tests; draft first.
10. App: role in the sharing panel, controls follow the role, refused
    batches explained; checked with two accounts on draft.

Docs pages on subtitld.org (review workflow, roles) once it is released.

## Not in this

- Notes on a time range with no subtitle: those are marks in the Comment
  category, as today.
- Importing review data from other tools' own formats (OOONA, CaptionHub
  exports); EBU STL comment fields.
- Notifications outside the app (e-mail when a note is written).
- Per-language roles (a reviewer only for pt-br): possible later as a
  `tracks` list on the membership.
