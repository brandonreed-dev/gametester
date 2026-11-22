using System.Collections.Generic;

namespace GameTester.Telemetry
{
    /// <summary>What this build can actually report. The host enables features only from here.</summary>
    public sealed class Capabilities
    {
        public bool Entities = true;
        public bool EntityVelocity = true;
        public bool EntityHitbox = true;
        public bool UiAffordances = true;
        public bool FrameTiming = true;
        public bool InputEcho = true;
        public bool Marks = true;
        public bool RngSeed;
        public int MaxEntities = 64;
        public int StateHz = 30;
        public int DisplayWidth;
        public int DisplayHeight;
    }

    public struct PlayerState
    {
        public float X;
        public float Y;
        public float VX;
        public float VY;
        public bool HasVelocity;
        public float Hp;
        public int Gold;
        public bool HasGold;
    }

    public struct EntityState
    {
        public int Id;
        public string Type;
        public float X;
        public float Y;
        public float VX;
        public float VY;
        public bool HasVelocity;
        public float HitRadius;
        public int TtlMs;
        public bool HasTtl;
        public string State;
    }

    public struct UiAffordance
    {
        public string Id;
        public string Label;
        public float X;
        public float Y;
        public float Width;
        public float Height;
        public bool Enabled;
    }

    /// <summary>Reused every tick. Collections are cleared, never reallocated.</summary>
    public sealed class StateSnapshot
    {
        public readonly List<EntityState> Entities = new List<EntityState>(64);
        public readonly List<UiAffordance> Affordances = new List<UiAffordance>(16);

        public string Scene;
        public string State;
        public string Screen;
        public PlayerState Player;

        public void Reset()
        {
            Scene = null;
            State = null;
            Screen = null;
            Player = default(PlayerState);
            Entities.Clear();
            Affordances.Clear();
        }
    }

    public struct PerfSample
    {
        public float FrameMs;
        public float Fps;
        public float CpuMs;
        public float GpuMs;
        public int DrawCalls;
        public int Tris;
        public float MemMb;
    }

    public sealed class HelloInfo
    {
        public string Engine = "unity";
        public string EngineVersion;
        public string BuildId;
        public string GameVersion;
        public string Variant = "B";
        public int Seed;
        public long UptimeMs;
        public long UtcMs;
        public string Abi;
        public int ApiLevel;
        public string Device;
    }

    public struct TouchEcho
    {
        public int Pointer;
        public float X;
        public float Y;
        public long EventTimeMs;
    }
}
