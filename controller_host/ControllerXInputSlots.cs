using System.Diagnostics;
using System.Runtime.InteropServices;

namespace VaporLockControllerHost;

internal readonly record struct ControllerSlotIdentity(byte Type, byte Subtype, ushort Flags, ushort Buttons,
    byte LeftTrigger, byte RightTrigger, short LeftX, short LeftY, short RightX, short RightY);

internal readonly record struct ControllerSlotSnapshot(ControllerSlotIdentity Identity, uint Packet, bool Neutral);

internal static class ControllerXInputSlots
{
    internal static ControllerSlotSnapshot?[] Capture()
    {
        var slots = new ControllerSlotSnapshot?[4];
        for (uint slot = 0; slot < slots.Length; slot++)
        {
            if (XInputGetCapabilities(slot, 0, out var capability) != 0 || XInputGetState(slot, out var state) != 0)
                continue;
            var pad = capability.Gamepad;
            var identity = new ControllerSlotIdentity(capability.Type, capability.Subtype, capability.Flags, pad.Buttons,
                pad.LeftTrigger, pad.RightTrigger, pad.LeftX, pad.LeftY, pad.RightX, pad.RightY);
            slots[slot] = new(identity, state.Packet, IsNeutral(state.Gamepad));
        }
        return slots;
    }

    internal static async Task<int?> WaitForAttachmentAsync(ControllerSlotSnapshot?[] before, TimeSpan timeout,
        Action? waitingForMovement = null)
    {
        var timer = Stopwatch.StartNew();
        var hinted = false;
        while (timer.Elapsed < timeout)
        {
            var after = Capture();
            if (IdentifyAttachment(before, after) is int slot) return slot;
            if (!hinted && AttachmentGroup(before, after) is not null)
            {
                hinted = true;
                waitingForMovement?.Invoke();
            }
            await Task.Delay(50);
        }
        return null;
    }

    internal static int? IdentifyAttachment(ControllerSlotSnapshot?[] before, ControllerSlotSnapshot?[] after)
    {
        if (AttachmentGroup(before, after) is not ControllerSlotIdentity group) return null;
        var candidates = Enumerable.Range(0, after.Length).Where(slot => after[slot]?.Identity == group).ToArray();
        if (candidates.Length == 1) return candidates[0];

        // Before engine input starts, the new controller is neutral. When an
        // existing pad is moving, that separates it from the new controller.
        var neutral = candidates.Where(slot => after[slot]!.Value.Neutral).ToArray();
        if (neutral.Length == 1) return neutral[0];

        // XInput retains the packet number when Windows moves a physical pad to
        // another slot. A new, idle device starts with packet 0 or 1.
        var fresh = neutral.Where(slot => after[slot]!.Value.Packet <= 1).ToArray();
        var previous = before.Where(item => item?.Identity == group).Select(item => item!.Value.Packet).ToArray();
        var retained = candidates.Where(slot => after[slot]!.Value.Packet > 1)
            .Select(slot => after[slot]!.Value.Packet).Order().ToArray();
        return fresh.Length == 1 && previous.All(packet => packet > 1)
            && previous.Order().SequenceEqual(retained) ? fresh[0] : null;
    }

    private static ControllerSlotIdentity? AttachmentGroup(ControllerSlotSnapshot?[] before, ControllerSlotSnapshot?[] after)
    {
        if (after.Count(item => item.HasValue) != before.Count(item => item.HasValue) + 1) return null;
        var groups = after.Where(item => item.HasValue).Select(item => item!.Value.Identity).Distinct();
        ControllerSlotIdentity? added = null;
        foreach (var group in groups.Concat(before.Where(item => item.HasValue).Select(item => item!.Value.Identity)).Distinct())
        {
            var delta = after.Count(item => item?.Identity == group) - before.Count(item => item?.Identity == group);
            if (delta == 0) continue;
            if (delta != 1 || added.HasValue) return null;
            added = group;
        }
        return added;
    }

    private static bool IsNeutral(Gamepad pad) => pad.Buttons == 0 && pad.LeftTrigger == 0 && pad.RightTrigger == 0
        && Math.Abs((int)pad.LeftX) <= 2 && Math.Abs((int)pad.LeftY) <= 2
        && Math.Abs((int)pad.RightX) <= 2 && Math.Abs((int)pad.RightY) <= 2;

    [StructLayout(LayoutKind.Sequential)]
    private struct Gamepad
    {
        internal ushort Buttons;
        internal byte LeftTrigger, RightTrigger;
        internal short LeftX, LeftY, RightX, RightY;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct Capabilities
    {
        internal byte Type, Subtype;
        internal ushort Flags;
        internal Gamepad Gamepad;
        internal ushort LeftMotor, RightMotor;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct State
    {
        internal uint Packet;
        internal Gamepad Gamepad;
    }

    [DllImport("xinput1_4.dll", ExactSpelling = true)]
    [DefaultDllImportSearchPaths(DllImportSearchPath.System32)]
    private static extern uint XInputGetCapabilities(uint slot, uint flags, out Capabilities caps);
    [DllImport("xinput1_4.dll", ExactSpelling = true)]
    [DefaultDllImportSearchPaths(DllImportSearchPath.System32)]
    private static extern uint XInputGetState(uint slot, out State state);
}
