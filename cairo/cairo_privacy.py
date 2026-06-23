"""
Cairo privacy respect system — Level 2 (Eyes Off) & Level 3 (Ghost Mode).
Aligned with CAIRO Blueprint V4 — zero-leak silent gating.
"""

class CairoPrivacy:
    def __init__(self):
        self.eyes_off = False
        self.ghost_mode = False
        self.lockdown = False

    def handle_command(self, user_input: str) -> str | None:
        """
        Handle local privacy overrides. 
        Returns response string if handled, or None if the request should bypass privacy checks.
        """
        text = user_input.lower().strip()

        # 1. Break Ghost Mode (The wake word/recovery commands)
        if self.ghost_mode:
            wake_triggers = [
                "hey cairo", "cairo wake up", "wake up cairo", 
                "cairo come back", "come back", "exit ghost", "deactivate ghost"
            ]
            if any(p in text for p in wake_triggers):
                self.ghost_mode = False
                return "Back, boss. Systems online."
            else:
                # Absolute silent wall while Ghost Mode is active
                return ""

        # 2. Level 2: Eyes Off Toggle
        eyes_off_triggers = ["eyes off", "cairo eyes off", "blind mode", "disable vision", "stop watching"]
        if any(p in text for p in eyes_off_triggers):
            if not self.eyes_off:
                self.eyes_off = True
                return "Eyes off, boss. Screen capture and local vision suspended — audio only."
            return "Vision is already suspended, boss."

        eyes_on_triggers = ["eyes on", "cairo eyes on", "enable vision", "start watching", "look at screen"]
        if any(p in text for p in eyes_on_triggers):
            if self.eyes_off:
                self.eyes_off = False
                return "Eyes on, boss. Environmental and screen awareness restored."
            return "Vision is already active, boss."

        # 3. Level 3: Ghost Mode Entry
        ghost_triggers = ["ghost mode", "cairo ghost mode", "go dark", "disappear", "silent running"]
        if any(p in text for p in ghost_triggers):
            self.ghost_mode = True
            # Let main.py receive this specific string to trigger the clean shutdown tone
            return "Entering Ghost Mode, boss. Going silent."

        # 4. State queries (Quiet diagnostic checks)
        if "cairo status" in text or "privacy status" in text:
            status_lines = [
                "Status diagnostic:",
                f"- Vision: {'SUSPENDED (Eyes Off)' if self.eyes_off else 'ACTIVE'}",
                f"- Ghost Mode: {'ACTIVE' if self.ghost_mode else 'OFF'}",
                f"- Security Boundaries: {'LOCKDOWN ACTIVE' if self.lockdown else 'SECURE'}"
            ]
            return "\n".join(status_lines)

        return None

    def enter_lockdown(self) -> str:
        self.lockdown = True
        return "Unauthorized user detected. Transitioning to Lockdown Protocol."

    def exit_lockdown(self) -> None:
        self.lockdown = False