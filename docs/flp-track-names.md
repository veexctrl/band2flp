# Audio playlist track names

The exporter preserves nonblank `Track.name` values already present in the
neutral model on audio playlist rows. It does not derive names from opaque
GarageBand identifiers, source filenames or MIDI sequence-label candidates.
Unknown or whitespace-only names retain the generic GarageBand Track label.
Names are not instrument assignments or evidence of source track identity.

Valid Unicode text, including non-ASCII and supplementary characters, is
preserved without truncation or normalization. Embedded NUL, malformed
Unicode and nonstring values are rejected with errors that do not echo the
name. If multiple neutral tracks share a row index, matching known names or
unknown names can coexist; conflicting known names are rejected rather than
silently picking one. The neutral input is not modified.

The exporter checks the intended name against the reparsed base32 project's
visible track row. PyFLP inserts the name before the next TrackID.Data
separator, so the insertion collection index is one greater than the parsed
row index. The final FL25 native80 verifier preserves all non-playlist
bytes, including these name events. Synthetic tests exercise Unicode export,
unknown fallback, duplicate-row conflicts and malformed names. The complete
configured suite passes with 294 tests and 52 subtests, no skips.

GarageBand track-name recovery remains incomplete. This behavior applies
when a caller or future validated parser supplies a name; current provisional
track ordering and MIDI labeling retain their existing caveats. A fresh
native FL Studio GUI check remains unavailable in this environment. Names
stored in an exported project are user content; do not treat FLPs or their
reports as anonymized public research artifacts.

Templates can have empty playlists but pre-existing track labels. Naming now
uses fresh separator-based groups, updates an existing label in place and
updates every duplicate label to the same intended value while preserving event structure. Missing labels are inserted before the next
track separator. The same setter is used for audio and MIDI-preview rows.
Synthetic roundtrip tests verify named-template export, adjacent rows,
repeated updates and agreement of duplicate labels. This corrects the earlier
append-only handling, which could retain the old template label.

An attempted duplicate-removal implementation disturbed shared PyFLP event
indexes in the synthetic saved-output test. It was rejected before commit.
Updating all existing label values avoids that index mutation. The verified
suite now contains 296 tests and 52 subtests, with no skips in the configured
environment. No native application behavior beyond prior evidence is claimed.
