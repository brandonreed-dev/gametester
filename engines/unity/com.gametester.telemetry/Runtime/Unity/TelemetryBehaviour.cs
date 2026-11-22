using System;
using UnityEngine;
using UnityEngine.Profiling;
using UnityEngine.SceneManagement;

namespace GameTester.Telemetry
{
    /// <summary>
    /// Hidden runtime host. Created automatically in builds that define
    /// <c>GAMETESTER_TELEMETRY</c>; never added by hand.
    /// </summary>
    [DefaultExecutionOrder(-1000)]
    [AddComponentMenu("")]
    public sealed class TelemetryBehaviour : MonoBehaviour
    {
        private TelemetryConfig _config;
        private TelemetrySender _sender;
        private JsonWriter _writer;
        private StateSnapshot _snapshot;
        private Capabilities _capabilities;
        private InputEcho _inputEcho;
        private FrameStats _frames;
        private string _sceneName = "unknown";
        private float _stateInterval = 1f / 30f;
        private float _stateAccumulator;
        private float _perfAccumulator;
        private bool _running;
        private bool _capabilitiesSent;
        private bool _sendPerf = true;
        private bool _disposed;

        public bool IsRunning
        {
            get { return _running; }
        }

        [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.BeforeSceneLoad)]
        private static void Bootstrap()
        {
#if GAMETESTER_TELEMETRY
            if (GameTesterTelemetry.Instance != null)
            {
                return;
            }

            GameObject host = new GameObject("GameTesterTelemetry");
            host.hideFlags = HideFlags.HideAndDontSave;
            UnityEngine.Object.DontDestroyOnLoad(host);
            host.AddComponent<TelemetryBehaviour>();
#endif
        }

        private void Awake()
        {
            if (GameTesterTelemetry.Instance != null && GameTesterTelemetry.Instance != this)
            {
                Destroy(gameObject);
                return;
            }

            GameTesterTelemetry.Instance = this;
            _config = TelemetryConfig.Load();

            string host = _config != null
                ? _config.ResolveHost()
                : (Application.platform == RuntimePlatform.Android ? "10.0.2.2" : "127.0.0.1");
            int udpPort = _config != null ? _config.UdpPort : 9871;
            int tcpPort = _config != null ? _config.TcpPort : 9872;
            float stateHz = _config != null ? _config.StateHz : 30f;
            _sendPerf = _config == null || _config.SendPerf;

            _stateInterval = 1f / Mathf.Clamp(stateHz, 1f, 60f);
            _writer = new JsonWriter(16384);
            _snapshot = new StateSnapshot();
            _capabilities = new Capabilities();
            _capabilities.StateHz = Mathf.RoundToInt(1f / _stateInterval);
            _frames = new FrameStats(256);
            _inputEcho = new InputEcho(this);

            _sender = new TelemetrySender(
                new UdpSender(host, udpPort),
                new TcpSender(host, tcpPort));
            _sender.Start();

            _sceneName = SceneManager.GetActiveScene().name;
            _running = true;

            Application.quitting += HandleQuit;
            SceneManager.sceneLoaded += HandleSceneLoaded;

            SendHello();
        }

        private void Update()
        {
            if (!_running)
            {
                return;
            }

            double nowMs = NowMs();
            _inputEcho.Poll(nowMs);

            _stateAccumulator += Time.unscaledDeltaTime;
            if (_stateAccumulator >= _stateInterval)
            {
                _stateAccumulator = 0f;
                PublishState(nowMs);
            }
        }

        private void LateUpdate()
        {
            if (!_running)
            {
                return;
            }

            float deltaMs = Time.unscaledDeltaTime * 1000f;
            _frames.Add(deltaMs);

            if (!_sendPerf)
            {
                return;
            }

            _perfAccumulator += Time.unscaledDeltaTime;
            if (_perfAccumulator >= 1f)
            {
                _perfAccumulator = 0f;
                PublishPerf(NowMs());
            }
        }

        private void OnDestroy()
        {
            Application.quitting -= HandleQuit;
            SceneManager.sceneLoaded -= HandleSceneLoaded;

            if (ReferenceEquals(GameTesterTelemetry.Instance, this))
            {
                GameTesterTelemetry.Instance = null;
            }

            Shutdown();
        }

        private static readonly FrameTiming[] TimingScratch = new FrameTiming[1];

        private void PublishState(double nowMs)
        {
            EnsureCapabilities();

            IStateProvider provider = GameTesterTelemetry.Provider;
            _snapshot.Reset();
            _snapshot.Scene = _sceneName;

            if (provider != null)
            {
                provider.FillState(_snapshot);
            }

            if (string.IsNullOrEmpty(_snapshot.Scene))
            {
                _snapshot.Scene = _sceneName;
            }

            if (string.IsNullOrEmpty(_snapshot.Screen))
            {
                _snapshot.Screen = _sceneName;
            }

            int overflow = _snapshot.Entities.Count - _capabilities.MaxEntities;
            if (overflow > 0)
            {
                _snapshot.Entities.RemoveRange(_capabilities.MaxEntities, overflow);
            }

            _writer.Reset();
            Protocol.WriteState(_writer, _snapshot, (long)nowMs);
            _sender.PublishState(_writer);
        }

        private void PublishPerf(double nowMs)
        {
            PerfSample sample = new PerfSample();
            sample.FrameMs = _frames.Mean();
            sample.Fps = _frames.Fps();
            sample.MemMb = Profiler.GetTotalAllocatedMemoryLong() / (1024f * 1024f);

#if UNITY_2020_2_OR_NEWER
            if (FrameTimingManager.GetCpuTimerFrequency() > 0)
            {
                uint count = FrameTimingManager.GetLatestTimings(1, TimingScratch);
                if (count > 0)
                {
                    sample.CpuMs = (float)TimingScratch[0].cpuFrameTime;
                    sample.GpuMs = (float)TimingScratch[0].gpuFrameTime;
                }
            }
#endif

            _writer.Reset();
            Protocol.WritePerf(_writer, sample, (long)nowMs);
            _sender.PublishState(_writer);
        }

        private void EnsureCapabilities()
        {
            if (_capabilitiesSent)
            {
                return;
            }

            IStateProvider provider = GameTesterTelemetry.Provider;
            if (provider != null)
            {
                provider.FillCapabilities(_capabilities);
            }

            if (_config != null && !_config.EnableInputEcho)
            {
                _capabilities.InputEcho = false;
            }

            _capabilities.StateHz = Mathf.RoundToInt(1f / _stateInterval);
            _capabilities.DisplayWidth = Screen.width;
            _capabilities.DisplayHeight = Screen.height;
            if (_capabilities.MaxEntities < 0)
            {
                _capabilities.MaxEntities = 0;
            }

            _writer.Reset();
            Protocol.WriteCapabilities(_writer, _capabilities);
            _sender.PublishReliable(_writer);
            _capabilitiesSent = true;
        }

        private void SendHello()
        {
            HelloInfo hello = new HelloInfo();
            hello.EngineVersion = Application.unityVersion;
            hello.BuildId = SafeBuildGuid();
            hello.GameVersion = Application.version;
            hello.Variant = _config != null && !string.IsNullOrEmpty(_config.Variant)
                ? _config.Variant
                : "B";
            hello.Seed = _config != null ? _config.Seed : 0;
            hello.UptimeMs = (long)(Time.realtimeSinceStartupAsDouble * 1000.0);
            hello.UtcMs = DateTimeOffset.UtcNow.ToUnixTimeMilliseconds();
            hello.Abi = IntPtr.Size == 8 ? "64-bit" : "32-bit";
            hello.ApiLevel = ParseApiLevel();
            hello.Device = SystemInfo.deviceModel;

            _writer.Reset();
            Protocol.WriteHello(_writer, hello);
            _sender.PublishReliable(_writer);
        }

        public void Mark(string label, string note)
        {
            if (!_running)
            {
                return;
            }

            _writer.Reset();
            Protocol.WriteMark(_writer, label, note, NowMs());
            _sender.PublishReliable(_writer);
        }

        public void Event(string ev, string level, double durationMs)
        {
            if (!_running)
            {
                return;
            }

            _writer.Reset();
            Protocol.WriteEvent(_writer, ev, level, durationMs, NowMs());
            _sender.PublishReliable(_writer);
        }

        public void Assert(string id, bool ok, string message, string severity)
        {
            if (!_running)
            {
                return;
            }

            _writer.Reset();
            Protocol.WriteAssert(_writer, id, ok, message, severity, NowMs());
            _sender.PublishReliable(_writer);
        }

        public void EmitEcho(int pointer, string action, float x, float y, double? timeMs)
        {
            if (!_running || !_capabilities.InputEcho)
            {
                return;
            }

            TouchEcho echo = new TouchEcho();
            echo.Pointer = pointer;
            echo.X = x;
            echo.Y = y;
            echo.EventTimeMs = (long)(timeMs ?? NowMs());

            _writer.Reset();
            Protocol.WriteInputEcho(_writer, action, echo);
            _sender.PublishReliable(_writer);
        }

        private void HandleSceneLoaded(Scene scene, LoadSceneMode mode)
        {
            _sceneName = scene.name;
            if (_capabilities.Marks)
            {
                Mark("scene:" + scene.name, null);
            }
        }

        private void HandleQuit()
        {
            if (!_running)
            {
                return;
            }

            _writer.Reset();
            Protocol.WriteBye(_writer, NowMs());
            _sender.PublishReliable(_writer);
            _sender.Flush(200);
            _running = false;
        }

        private void Shutdown()
        {
            if (_disposed)
            {
                return;
            }

            _disposed = true;
            _running = false;

            if (_sender != null)
            {
                _sender.Dispose();
                _sender = null;
            }
        }

        private static double NowMs()
        {
            return Time.realtimeSinceStartupAsDouble * 1000.0;
        }

        private static string SafeBuildGuid()
        {
            try
            {
                return Application.buildGUID;
            }
            catch (Exception)
            {
                return "unknown";
            }
        }

        private static int ParseApiLevel()
        {
            string os = SystemInfo.operatingSystem;
            int index = os.IndexOf("API-", StringComparison.Ordinal);
            if (index < 0)
            {
                return 0;
            }

            int value = 0;
            for (int i = index + 4; i < os.Length; i++)
            {
                char c = os[i];
                if (c < '0' || c > '9')
                {
                    break;
                }

                value = value * 10 + (c - '0');
            }

            return value;
        }

    }
}
