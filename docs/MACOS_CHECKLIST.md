# macOS checklist — 0.5.2 (OPTIONAL)

**Optional. This is not a release gate.** 0.5.0/0.5.2 were released on automated evidence. That evidence is your real-Mac `tools/mac-qualify.fish` run of rc7 plus Textual pilot tests and headless screenshots. Use this list only if you want to check the UI by eye in Ghostty.

Your rc5 manual run already passed: version, capabilities, launch, theme, layout, tabs, Discover opening from every tab, and focus return. Those checks are not repeated here. Use Ghostty and Fish.

```fish
set -x SSHUSH /tmp/sshush-mac-check312/bin/sshush
set -x SSHUSH_LIVE "$HOME/Library/Application Support/sshush-mac-live-check"
shasum -a 256 ~/.ssh/* 2>/dev/null > /tmp/ssh-before.txt
$SSHUSH --state $SSHUSH_LIVE tui
```

The first open creates `$SSHUSH_LIVE` if it is missing.

1. [ ] **Discover and approve.** Open Network > Discover interfaces.
   - Pick your LAN prefix by typing its number in `No.` or from the dropdown (usually `en0` with an IPv4 /24).
   - The line under the picker reads `Selected [N] en0 192.168.x.0/24. To approve, type exactly: APPROVE en0 192.168.x.0/24`. Type that line into **Approval line**, then press **Approve selected** (or Enter).
   - Expected: the field clears, `en0 … is approved` appears, the row shows `APPROVED`, focus moves to **Check address**, and **Revoke selected** replaces Approve selected. **Done** is always shown.
   - A wrong line shows `Not approved: the line does not match. Type exactly: …`. Typing an address (for example your Mac's IP) in Approval line checks it as an address instead; it is never approved.
2. [ ] **Public address denied.** Type `1.1.1.1` in **Check address** and press **Check**.
   - Expected: `1.1.1.1: DENIED …`.
   - Optional: a LAN address in the approved prefix shows `ALLOWED via en0 …`. Press Done.
3. [ ] **Topology empty, then populated.**
   - Press `2`. Expected: `No devices yet. Add one in Inventory…`.
   - Press `1`, then `n`, and add one device. Press `2` again. Expected: the device appears.
4. [ ] **Protected key.** Key generation does not need step 1.
   - Press `4`. Enter a purpose and a comment, and the same passphrase in both boxes. Click **Generate protected key**.
   - Expected: `Generated protected key SHA256:…` and `Private key …/keys/<purpose>/key_… (mode 0600)`.
   - While the TUI is open, run this in another Ghostty tab (Fish). The passphrase is read without echo and never appears in a command line:
     ```fish
     read -s -P 'passphrase: ' pp; ps -axww -o args | string match -q -- "*$pp*"; and echo FOUND; or echo not-found; set -e pp
     ```
     Expected: `not-found`.
   - Then run `stat -f '%Sp' "<private key path shown>"`. Expected: `-rw-------`.
5. [ ] **Optional pin and check, to a host you own.**
   - In Enrollment, preview the pin and retype the fingerprint you read on that host.
   - In Topology, run Preview directed check, then Approve and run. VERIFIED appears only when the check succeeds.
6. [ ] **Preferences persist.**
   - Change the theme, the topology mode (View), the sidebar (`b`) and the tab. Quit with `q`.
   - Reopen with `$SSHUSH --state $SSHUSH_LIVE tui`. Expected: all four are unchanged, and nothing connects on its own.
7. [ ] **Other sizes.** Resize Ghostty to 100×30, 80×24 and 70×24, pressing `b` at each size to toggle the sidebar.
   - Expected: nothing is clipped, and the Discover buttons stay visible and clickable.
8. [ ] **NO_COLOR.** `env NO_COLOR=1 $SSHUSH --state $SSHUSH_LIVE tui` shows the monochrome interface. Quit.
9. [ ] **Option key.** Alt-letter menus such as Option+N for Network need Ghostty's `macos-option-as-alt = true`.
   - With that setting, Option+N opens Network.
   - Without it, F10 still works, and Option types special characters. That is not a failure.
10. [ ] **~/.ssh unchanged.** `shasum -a 256 ~/.ssh/* 2>/dev/null | diff /tmp/ssh-before.txt -` prints nothing.

Automated part, optional: `fish tools/mac-qualify.fish --state "$SSHUSH_LIVE"`.
