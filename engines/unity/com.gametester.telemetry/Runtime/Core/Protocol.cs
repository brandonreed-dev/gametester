namespace GameTester.Telemetry
{
    /// <summary>
    /// Serializes protocol v1 messages. One method per message type; each opens and closes its own
    /// JSON object so a single <see cref="JsonWriter"/> can be reused for every message.
    /// </summary>
    public static class Protocol
    {
        public const int Version = 1;
        public const string SchemaHash = "a91c3f";

        private static void Envelope(JsonWriter writer, string type, long tMonotonicMs)
        {
            writer.StartObject();
            writer.Property("type");
            writer.String(type);
            writer.Property("protocol");
            writer.Number(Version);
            writer.Property("schema");
            writer.String(SchemaHash);

            if (tMonotonicMs >= 0)
            {
                writer.Property("t_mono_ms");
                writer.Number(tMonotonicMs);
            }
        }

        public static void WriteHello(JsonWriter writer, HelloInfo hello)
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
                writer.Number(hello.Seed);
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
            writer.Number(hello.ApiLevel);
            writer.Property("device");
            writer.String(hello.Device);
            writer.EndObject();

            writer.EndObject();
        }

        public static void WriteCapabilities(JsonWriter writer, Capabilities caps)
        {
            Envelope(writer, "capabilities", -1);

            writer.Property("entities");
            writer.Bool(caps.Entities);
            writer.Property("entity_velocity");
            writer.Bool(caps.EntityVelocity);
            writer.Property("entity_hitbox");
            writer.Bool(caps.EntityHitbox);
            writer.Property("ui_affordances");
            writer.Bool(caps.UiAffordances);
            writer.Property("frame_timing");
            writer.Bool(caps.FrameTiming);
            writer.Property("input_echo");
            writer.Bool(caps.InputEcho);
            writer.Property("marks");
            writer.Bool(caps.Marks);
            writer.Property("rng_seed");
            writer.Bool(caps.RngSeed);
            writer.Property("max_entities");
            writer.Number(caps.MaxEntities);
            writer.Property("state_hz");
            writer.Number(caps.StateHz);

            if (caps.DisplayWidth > 0 && caps.DisplayHeight > 0)
            {
                writer.Property("display");
                writer.StartObject();
                writer.Property("width");
                writer.Number(caps.DisplayWidth);
                writer.Property("height");
                writer.Number(caps.DisplayHeight);
                writer.EndObject();
            }

            writer.EndObject();
        }

        public static void WriteState(JsonWriter writer, StateSnapshot snapshot, long tMonotonicMs)
        {
            Envelope(writer, "state", tMonotonicMs);

            writer.Property("scene");
            writer.String(snapshot.Scene);
            if (snapshot.State != null)
            {
                writer.Property("state");
                writer.String(snapshot.State);
            }

            writer.Property("player");
            writer.StartObject();
            writer.Property("pos");
            writer.StartArray();
            writer.Number(snapshot.Player.X, 2);
            writer.Number(snapshot.Player.Y, 2);
            writer.EndArray();

            if (snapshot.Player.HasVelocity)
            {
                writer.Property("vel");
                writer.StartArray();
                writer.Number(snapshot.Player.VX, 2);
                writer.Number(snapshot.Player.VY, 2);
                writer.EndArray();
            }

            writer.Property("hp");
            writer.Number(snapshot.Player.Hp, 2);

            if (snapshot.Player.HasGold)
            {
                writer.Property("res");
                writer.StartObject();
                writer.Property("gold");
                writer.Number(snapshot.Player.Gold);
                writer.EndObject();
            }

            writer.EndObject();

            if (snapshot.Entities.Count > 0)
            {
                writer.Property("entities");
                writer.StartArray();
                for (int i = 0; i < snapshot.Entities.Count; i++)
                {
                    EntityState entity = snapshot.Entities[i];
                    writer.StartObject();
                    writer.Property("id");
                    writer.Number(entity.Id);
                    writer.Property("type");
                    writer.String(entity.Type);
                    writer.Property("pos");
                    writer.StartArray();
                    writer.Number(entity.X, 2);
                    writer.Number(entity.Y, 2);
                    writer.EndArray();

                    if (entity.HasVelocity)
                    {
                        writer.Property("vel");
                        writer.StartArray();
                        writer.Number(entity.VX, 2);
                        writer.Number(entity.VY, 2);
                        writer.EndArray();
                    }

                    if (entity.HitRadius > 0f)
                    {
                        writer.Property("r_hit");
                        writer.Number(entity.HitRadius, 2);
                    }

                    if (entity.HasTtl)
                    {
                        writer.Property("ttl_ms");
                        writer.Number(entity.TtlMs);
                    }

                    if (entity.State != null)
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

            if (snapshot.Affordances.Count > 0)
            {
                writer.Property("affordances");
                writer.StartArray();
                for (int i = 0; i < snapshot.Affordances.Count; i++)
                {
                    UiAffordance affordance = snapshot.Affordances[i];
                    writer.StartObject();
                    writer.Property("id");
                    writer.String(affordance.Id);
                    if (affordance.Label != null)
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
                    writer.Bool(affordance.Enabled);
                    writer.EndObject();
                }

                writer.EndArray();
            }

            writer.EndObject();
            writer.EndObject();
        }

        public static void WritePerf(JsonWriter writer, PerfSample perf, long tMonotonicMs)
        {
            Envelope(writer, "perf", tMonotonicMs);

            writer.Property("frame_ms");
            writer.Number(perf.FrameMs, 2);
            writer.Property("fps");
            writer.Number(perf.Fps, 2);

            if (perf.CpuMs > 0f)
            {
                writer.Property("cpu_ms");
                writer.Number(perf.CpuMs, 2);
            }

            if (perf.GpuMs > 0f)
            {
                writer.Property("gpu_ms");
                writer.Number(perf.GpuMs, 2);
            }

            if (perf.DrawCalls > 0)
            {
                writer.Property("draw_calls");
                writer.Number(perf.DrawCalls);
            }

            if (perf.Tris > 0)
            {
                writer.Property("tris");
                writer.Number(perf.Tris);
            }

            if (perf.MemMb > 0f)
            {
                writer.Property("mem_mb");
                writer.Number(perf.MemMb, 1);
            }

            writer.EndObject();
        }

        public static void WriteEvent(
            JsonWriter writer,
            string ev,
            string level,
            double durationMs,
            long tMonotonicMs)
        {
            Envelope(writer, "event", tMonotonicMs);

            writer.Property("ev");
            writer.String(ev);

            if (level != null)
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

        public static void WriteMark(
            JsonWriter writer,
            string label,
            string note,
            long tMonotonicMs)
        {
            Envelope(writer, "mark", tMonotonicMs);

            writer.Property("label");
            writer.String(label);

            if (note != null)
            {
                writer.Property("note");
                writer.String(note);
            }

            writer.EndObject();
        }

        public static void WriteInputEcho(
            JsonWriter writer,
            string action,
            TouchEcho echo)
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
            writer.Number(echo.Pointer);

            writer.EndObject();
        }

        public static void WriteAssert(
            JsonWriter writer,
            string id,
            bool ok,
            string message,
            string severity,
            long tMonotonicMs)
        {
            Envelope(writer, "assert", tMonotonicMs);

            writer.Property("id");
            writer.String(id);
            writer.Property("ok");
            writer.Bool(ok);

            if (message != null)
            {
                writer.Property("message");
                writer.String(message);
            }

            if (severity != null)
            {
                writer.Property("severity");
                writer.String(severity);
            }

            writer.EndObject();
        }

        public static void WriteBye(JsonWriter writer, long tMonotonicMs)
        {
            Envelope(writer, "bye", tMonotonicMs);
            writer.EndObject();
        }
    }
}
