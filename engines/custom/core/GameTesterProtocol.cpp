#include "Core/GameTesterCore.h"

namespace GameTesterCore
{
    namespace
    {
        void Envelope(JsonWriter& writer, const char* type, int64_t tMonotonicMs)
        {
            writer.StartObject();
            writer.Property("type");
            writer.String(type);
            writer.Property("protocol");
            writer.Number(static_cast<int64_t>(kProtocolVersion));
            writer.Property("schema");
            writer.String(kSchemaHash);

            if (tMonotonicMs >= 0)
            {
                writer.Property("t_mono_ms");
                writer.Number(tMonotonicMs);
            }
        }
    }

    void StateSnapshot::Reset()
    {
        Scene = nullptr;
        State = nullptr;
        Screen = nullptr;
        Player = PlayerState();
        EntityCount = 0;
        AffordanceCount = 0;

        for (int32_t index = 0; index < kMaxEntities; ++index)
        {
            Entities[index] = EntityState();
        }

        for (int32_t index = 0; index < kMaxAffordances; ++index)
        {
            Affordances[index] = UiAffordance();
        }
    }

    void WriteHello(JsonWriter& writer, const HelloInfo& hello)
    {
        Envelope(writer, "hello", -1);

        writer.Property("engine");
        writer.String(hello.Engine);
        writer.Property("engine_version");
        writer.String(hello.EngineVersion);
        writer.Property("build_id");
        writer.String(hello.BuildId);
        writer.Property("game_version");
        writer.String(hello.GameVersion);
        writer.Property("variant");
        writer.String(hello.Variant);

        if (hello.Seed != 0)
        {
            writer.Property("seed");
            writer.Number(static_cast<int64_t>(hello.Seed));
        }

        writer.Property("clock");
        writer.StartObject();
        writer.Property("uptime_ms");
        writer.Number(hello.UptimeMs);
        writer.Property("utc_ms");
        writer.Number(hello.UtcMs);
        writer.EndObject();

        writer.Property("target");
        writer.StartObject();
        writer.Property("abi");
        writer.String(hello.Abi);
        writer.Property("api");
        writer.Number(static_cast<int64_t>(hello.ApiLevel));
        writer.Property("device");
        writer.String(hello.Device);
        writer.EndObject();

        writer.EndObject();
    }

    void WriteCapabilities(JsonWriter& writer, const Capabilities& capabilities)
    {
        Envelope(writer, "capabilities", -1);

        writer.Property("entities");
        writer.Bool(capabilities.bEntities);
        writer.Property("entity_velocity");
        writer.Bool(capabilities.bEntityVelocity);
        writer.Property("entity_hitbox");
        writer.Bool(capabilities.bEntityHitbox);
        writer.Property("ui_affordances");
        writer.Bool(capabilities.bUiAffordances);
        writer.Property("frame_timing");
        writer.Bool(capabilities.bFrameTiming);
        writer.Property("input_echo");
        writer.Bool(capabilities.bInputEcho);
        writer.Property("marks");
        writer.Bool(capabilities.bMarks);
        writer.Property("rng_seed");
        writer.Bool(capabilities.bRngSeed);
        writer.Property("max_entities");
        writer.Number(static_cast<int64_t>(capabilities.MaxEntities));
        writer.Property("state_hz");
        writer.Number(static_cast<int64_t>(capabilities.StateHz));

        if (capabilities.DisplayWidth > 0 && capabilities.DisplayHeight > 0)
        {
            writer.Property("display");
            writer.StartObject();
            writer.Property("width");
            writer.Number(static_cast<int64_t>(capabilities.DisplayWidth));
            writer.Property("height");
            writer.Number(static_cast<int64_t>(capabilities.DisplayHeight));
            writer.EndObject();
        }

        writer.EndObject();
    }

    void WriteState(JsonWriter& writer, const StateSnapshot& snapshot, int64_t tMonotonicMs)
    {
        Envelope(writer, "state", tMonotonicMs);

        writer.Property("scene");
        writer.String(snapshot.Scene);
        if (snapshot.State != nullptr)
        {
            writer.Property("state");
            writer.String(snapshot.State);
        }

        writer.Property("player");
        writer.StartObject();
        writer.Property("pos");
        writer.StartArray();
        writer.Number(snapshot.Player.Position.X, 2);
        writer.Number(snapshot.Player.Position.Y, 2);
        writer.EndArray();

        if (snapshot.Player.bHasVelocity)
        {
            writer.Property("vel");
            writer.StartArray();
            writer.Number(snapshot.Player.Velocity.X, 2);
            writer.Number(snapshot.Player.Velocity.Y, 2);
            writer.EndArray();
        }

        writer.Property("hp");
        writer.Number(snapshot.Player.Hp, 2);

        if (snapshot.Player.bHasGold)
        {
            writer.Property("res");
            writer.StartObject();
            writer.Property("gold");
            writer.Number(static_cast<int64_t>(snapshot.Player.Gold));
            writer.EndObject();
        }

        writer.EndObject();

        if (snapshot.EntityCount > 0)
        {
            writer.Property("entities");
            writer.StartArray();
            for (int32_t index = 0; index < snapshot.EntityCount; ++index)
            {
                const EntityState& entity = snapshot.Entities[index];
                writer.StartObject();
                writer.Property("id");
                writer.Number(static_cast<int64_t>(entity.Id));
                writer.Property("type");
                writer.String(entity.Type);
                writer.Property("pos");
                writer.StartArray();
                writer.Number(entity.Position.X, 2);
                writer.Number(entity.Position.Y, 2);
                writer.EndArray();

                if (entity.bHasVelocity)
                {
                    writer.Property("vel");
                    writer.StartArray();
                    writer.Number(entity.Velocity.X, 2);
                    writer.Number(entity.Velocity.Y, 2);
                    writer.EndArray();
                }

                if (entity.HitRadius > 0.0)
                {
                    writer.Property("r_hit");
                    writer.Number(entity.HitRadius, 2);
                }

                if (entity.bHasTtl)
                {
                    writer.Property("ttl_ms");
                    writer.Number(static_cast<int64_t>(entity.TtlMs));
                }

                if (entity.State != nullptr)
                {
                    writer.Property("state");
                    writer.String(entity.State);
                }

                writer.EndObject();
            }

            writer.EndArray();
        }

        writer.Property("ui");
        writer.StartObject();
        writer.Property("screen");
        writer.String(snapshot.Screen);

        if (snapshot.AffordanceCount > 0)
        {
            writer.Property("affordances");
            writer.StartArray();
            for (int32_t index = 0; index < snapshot.AffordanceCount; ++index)
            {
                const UiAffordance& affordance = snapshot.Affordances[index];
                writer.StartObject();
                writer.Property("id");
                writer.String(affordance.Id);
                if (affordance.Label != nullptr)
                {
                    writer.Property("label");
                    writer.String(affordance.Label);
                }

                writer.Property("bounds");
                writer.StartArray();
                writer.Number(affordance.X, 1);
                writer.Number(affordance.Y, 1);
                writer.Number(affordance.Width, 1);
                writer.Number(affordance.Height, 1);
                writer.EndArray();
                writer.Property("enabled");
                writer.Bool(affordance.bEnabled);
                writer.EndObject();
            }

            writer.EndArray();
        }

        writer.EndObject();
        writer.EndObject();
    }

    void WritePerf(JsonWriter& writer, const PerfSample& perf, int64_t tMonotonicMs)
    {
        Envelope(writer, "perf", tMonotonicMs);

        writer.Property("frame_ms");
        writer.Number(perf.FrameMs, 2);
        writer.Property("fps");
        writer.Number(perf.Fps, 2);

        if (perf.CpuMs > 0.0)
        {
            writer.Property("cpu_ms");
            writer.Number(perf.CpuMs, 2);
        }

        if (perf.GpuMs > 0.0)
        {
            writer.Property("gpu_ms");
            writer.Number(perf.GpuMs, 2);
        }

        if (perf.DrawCalls > 0)
        {
            writer.Property("draw_calls");
            writer.Number(static_cast<int64_t>(perf.DrawCalls));
        }

        if (perf.Tris > 0)
        {
            writer.Property("tris");
            writer.Number(static_cast<int64_t>(perf.Tris));
        }

        if (perf.MemMb > 0.0)
        {
            writer.Property("mem_mb");
            writer.Number(perf.MemMb, 1);
        }

        writer.EndObject();
    }

    void WriteEvent(JsonWriter& writer, const char* event, const char* level, double durationMs, int64_t tMonotonicMs)
    {
        Envelope(writer, "event", tMonotonicMs);

        writer.Property("ev");
        writer.String(event);

        if (level != nullptr && level[0] != '\0')
        {
            writer.Property("level");
            writer.String(level);
        }

        if (durationMs > 0.0)
        {
            writer.Property("duration_ms");
            writer.Number(durationMs, 1);
        }

        writer.EndObject();
    }

    void WriteMark(JsonWriter& writer, const char* label, const char* note, int64_t tMonotonicMs)
    {
        Envelope(writer, "mark", tMonotonicMs);

        writer.Property("label");
        writer.String(label);

        if (note != nullptr && note[0] != '\0')
        {
            writer.Property("note");
            writer.String(note);
        }

        writer.EndObject();
    }

    void WriteInputEcho(JsonWriter& writer, const char* action, const TouchEcho& echo)
    {
        Envelope(writer, "input_echo", echo.EventTimeMs);

        writer.Property("ev");
        writer.String("touch");
        writer.Property("event_time_ms");
        writer.Number(echo.EventTimeMs);
        writer.Property("action");
        writer.String(action);
        writer.Property("x");
        writer.Number(echo.X, 1);
        writer.Property("y");
        writer.Number(echo.Y, 1);
        writer.Property("pointer");
        writer.Number(static_cast<int64_t>(echo.Pointer));

        writer.EndObject();
    }

    void WriteAssert(JsonWriter& writer, const char* id, bool ok, const char* message, const char* severity, int64_t tMonotonicMs)
    {
        Envelope(writer, "assert", tMonotonicMs);

        writer.Property("id");
        writer.String(id);
        writer.Property("ok");
        writer.Bool(ok);

        if (message != nullptr && message[0] != '\0')
        {
            writer.Property("message");
            writer.String(message);
        }

        if (severity != nullptr && severity[0] != '\0')
        {
            writer.Property("severity");
            writer.String(severity);
        }

        writer.EndObject();
    }

    void WriteBye(JsonWriter& writer, int64_t tMonotonicMs)
    {
        Envelope(writer, "bye", tMonotonicMs);
        writer.EndObject();
    }

}
