using UnityEngine;

namespace GameTester.Telemetry
{
    /// <summary>
    /// Echoes legacy <see cref="Input"/> touches when the legacy input manager is enabled.
    /// With the new Input System, forward touches through
    /// <see cref="GameTesterTelemetry.EchoTouch"/> instead — this package deliberately does not
    /// force a dependency on the Input System package.
    /// </summary>
    internal sealed class InputEcho
    {
        private const int MaxPointers = 10;

        private readonly TelemetryBehaviour _owner;
        private readonly bool[] _active = new bool[MaxPointers];
        private readonly Vector2[] _positions = new Vector2[MaxPointers];

        public InputEcho(TelemetryBehaviour owner)
        {
            _owner = owner;
        }

        public void Poll(double nowMs)
        {
#if ENABLE_LEGACY_INPUT_MANAGER
            int count = Input.touchCount;
            for (int i = 0; i < count; i++)
            {
                Touch touch = Input.GetTouch(i);
                int pointer = touch.fingerId;
                if (pointer < 0 || pointer >= MaxPointers)
                {
                    continue;
                }

                Vector2 position = touch.position;

                switch (touch.phase)
                {
                    case TouchPhase.Began:
                        _active[pointer] = true;
                        _positions[pointer] = position;
                        _owner.EmitEcho(pointer, "DOWN", position.x, position.y, nowMs);
                        break;

                    case TouchPhase.Moved:
                    case TouchPhase.Stationary:
                        if (_active[pointer] && Vector2.Distance(_positions[pointer], position) >= 1f)
                        {
                            _positions[pointer] = position;
                            _owner.EmitEcho(pointer, "MOVE", position.x, position.y, nowMs);
                        }

                        break;

                    case TouchPhase.Ended:
                    case TouchPhase.Canceled:
                        _active[pointer] = false;
                        _owner.EmitEcho(
                            pointer,
                            touch.phase == TouchPhase.Canceled ? "CANCEL" : "UP",
                            position.x,
                            position.y,
                            nowMs);
                        break;
                }
            }
#endif
        }
    }
}
