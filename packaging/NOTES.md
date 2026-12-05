Release zips are built with `packaging/make_release_zip.py <tree> <outdir>`. It always packs
`paste-blocks/test-blocks.zsh` from the tree at the pack commit, never from an earlier zip or a stale staging copy
(the v1.1.8 zip shipped a 13,613 byte helper against 14,560 bytes at the tag; that zip is left unchanged). At pack time
it checks that the working file, the committed blob at HEAD, and the entry read back from the finished zip are
byte-identical, and exits non-zero otherwise. Commit the tree before packing.

Archive note: commit `20226c1` in `/Users/Shared/GrokProjects/sshush-2026-11` (the 1.1.8 archive entry) is authored by
Grok Bot, not David. Archive history is not rewritten. This repo's config and every new commit use David P. Rush
<davidprush@gmail.com>. See HANDOVER.md in the ops-centre work dir (copy at the ops-centre root).
