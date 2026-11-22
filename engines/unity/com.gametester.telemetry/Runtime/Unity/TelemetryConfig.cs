using UnityEngine;

namespace GameTester.Telemetry
{
    /// <summary>
    /// Optional project configuration. Create one at
    /// <c>Assets/Resources/GameTesterTelemetryConfig.asset</c> to override the defaults.
    /// </summary>
    [CreateAssetMenu(
        fileName = "GameTesterTelemetryConfig",
        menuName = "GameTester/Telemetry Config",
        order = 10)]
    public sealed class TelemetryConfig : ScriptableObject
    {
        [Tooltip("Leave empty for 10.0.2.2 on Android (emulator → host loopback) and 127.0.0.1 elsewhere.")]
        public string HostOverride;

        [Tooltip("Lossy state/perf channel.")]
        public int UdpPort = 9871;

        [Tooltip("Reliable events, marks, asserts and input echo.")]
        public int TcpPort = 9872;

        [Range(1f, 60f)]
        public float StateHz = 30f;

        public bool SendPerf = true;

        [Tooltip("Build variant A-D from SPEC ADR-001. B is a release build with telemetry.")]
        public string Variant = "B";

        public int Seed;

        public bool EnableInputEcho = true;

        public string ResolveHost()
        {
            if (!string.IsNullOrEmpty(HostOverride))
            {
                return HostOverride;
            }

            return Application.platform == RuntimePlatform.Android ? "10.0.2.2" : "127.0.0.1";
        }

        public static TelemetryConfig Load()
        {
            return Resources.Load<TelemetryConfig>("GameTesterTelemetryConfig");
        }
    }
}
