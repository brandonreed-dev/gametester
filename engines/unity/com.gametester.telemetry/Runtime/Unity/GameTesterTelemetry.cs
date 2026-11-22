using System;
using UnityEngine;

namespace GameTester.Telemetry
{
    public enum TouchEchoPhase
    {
        Down = 0,
        Move = 1,
        Up = 2,
        Cancel = 3
    }

    /// <summary>
    /// Public entry point for game code. Safe to call from anywhere on the main thread; every call
    /// is a no-op when telemetry is not active (release builds, variant C/D).
    /// </summary>
    public static class GameTesterTelemetry
    {
        internal static TelemetryBehaviour Instance;
        internal static IStateProvider Provider;

        public static bool IsActive
        {
            get { return Instance != null && Instance.IsRunning; }
        }

        /// <summary>Register the game's state provider. Pass null to unregister.</summary>
        public static void RegisterProvider(IStateProvider provider)
        {
            Provider = provider;
        }

        /// <summary>A training label bound to the nearest frame. The cheapest, highest-value signal.</summary>
        public static void Mark(string label, string note = null)
        {
            if (Instance != null)
            {
                Instance.Mark(label, note);
            }
        }

        public static void Event(string ev, string level = null, double durationMs = 0.0)
        {
            if (Instance != null)
            {
                Instance.Event(ev, level, durationMs);
            }
        }

        public static void Assert(string id, bool ok, string message = null, string severity = null)
        {
            if (Instance != null)
            {
                Instance.Assert(id, ok, message, severity);
            }
        }

        /// <summary>
        /// Forward a touch when you use the new Input System or a custom backend.
        /// <paramref name="timeMs"/> defaults to the current realtime clock.
        /// </summary>
        public static void EchoTouch(
            int pointerId,
            TouchEchoPhase phase,
            float x,
            float y,
            double? timeMs = null)
        {
            if (Instance != null)
            {
                Instance.EmitEcho(pointerId, PhaseToAction(phase), x, y, timeMs);
            }
        }

        internal static string PhaseToAction(TouchEchoPhase phase)
        {
            switch (phase)
            {
                case TouchEchoPhase.Down:
                    return "DOWN";
                case TouchEchoPhase.Move:
                    return "MOVE";
                case TouchEchoPhase.Up:
                    return "UP";
                default:
                    return "CANCEL";
            }
        }
    }
}
