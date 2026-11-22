#if UNITY_EDITOR
using UnityEditor;
using UnityEditor.Build;

namespace GameTester.Telemetry.Editor
{
    /// <summary>Editor conveniences for the telemetry package. No runtime impact.</summary>
    internal static class TelemetryMenu
    {
        private const string Define = "GAMETESTER_TELEMETRY";

        [MenuItem("GameTester/Telemetry/Toggle GAMETESTER_TELEMETRY", priority = 20)]
        private static void ToggleDefine()
        {
            BuildTargetGroup group = EditorUserBuildSettings.selectedBuildTargetGroup;
            NamedBuildTarget named = NamedBuildTarget.FromBuildTargetGroup(group);

            string defines = PlayerSettings.GetScriptingDefineSymbols(named);
            bool present = Contains(defines, Define);

            string updated = present ? Remove(defines, Define) : Append(defines, Define);
            PlayerSettings.SetScriptingDefineSymbols(named, updated);

            UnityEngine.Debug.Log(
                $"[GameTester] {Define} {(present ? "removed from" : "added to")} {group}. " +
                "Rebuild for the change to take effect.");
        }

        [MenuItem("GameTester/Telemetry/Send Test Mark", priority = 21)]
        private static void SendTestMark()
        {
            if (!GameTesterTelemetry.IsActive)
            {
                UnityEngine.Debug.LogWarning(
                    "[GameTester] Telemetry is not active in this build. " +
                    "Add GAMETESTER_TELEMETRY and rebuild.");
                return;
            }

            GameTesterTelemetry.Mark("editor_test_mark", "sent from the Unity editor menu");
            UnityEngine.Debug.Log("[GameTester] Test mark sent.");
        }

        [MenuItem("GameTester/Telemetry/Send Test Mark", true)]
        private static bool ValidateTestMark()
        {
            return UnityEditor.EditorApplication.isPlaying;
        }

        private static bool Contains(string defines, string symbol)
        {
            foreach (string part in defines.Split(';'))
            {
                if (part.Trim() == symbol)
                {
                    return true;
                }
            }

            return false;
        }

        private static string Append(string defines, string symbol)
        {
            return string.IsNullOrEmpty(defines) ? symbol : defines.TrimEnd(';') + ";" + symbol;
        }

        private static string Remove(string defines, string symbol)
        {
            System.Collections.Generic.List<string> kept = new System.Collections.Generic.List<string>();
            foreach (string part in defines.Split(';'))
            {
                string trimmed = part.Trim();
                if (trimmed.Length > 0 && trimmed != symbol)
                {
                    kept.Add(trimmed);
                }
            }

            return string.Join(";", kept.ToArray());
        }
    }
}
#endif
