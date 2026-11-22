using GameTester.Telemetry;
using UnityEngine;

namespace GameTester.Samples
{
    /// <summary>
    /// Minimal integration: attach to any scene object, assign the player transform, and the host
    /// receives state at the configured rate. See Samples~/MinimalSetup/README.md.
    /// </summary>
    public sealed class MinimalStateProvider : MonoBehaviour, IStateProvider
    {
        [SerializeField] private Transform _player;
        [SerializeField] private string _sceneName = "level_01";
        [SerializeField] private string _stateName = "combat";
        [SerializeField] private string _screenName = "hud";

        private void OnEnable()
        {
            GameTesterTelemetry.RegisterProvider(this);
        }

        private void OnDisable()
        {
            GameTesterTelemetry.RegisterProvider(null);
        }

        public void FillCapabilities(Capabilities capabilities)
        {
            capabilities.Entities = true;
            capabilities.EntityVelocity = true;
            capabilities.EntityHitbox = true;
            capabilities.UiAffordances = true;
            capabilities.FrameTiming = true;
            capabilities.InputEcho = true;
            capabilities.Marks = true;
            capabilities.MaxEntities = 64;
        }

        public void FillState(StateSnapshot snapshot)
        {
            snapshot.Scene = _sceneName;
            snapshot.State = _stateName;
            snapshot.Screen = _screenName;

            Vector3 position = _player != null ? _player.position : Vector3.zero;
            snapshot.Player.X = position.x;
            snapshot.Player.Y = position.y;
            snapshot.Player.VX = 0f;
            snapshot.Player.VY = 0f;
            snapshot.Player.HasVelocity = true;
            snapshot.Player.Hp = 74f;
            snapshot.Player.Gold = 320;
            snapshot.Player.HasGold = true;

            snapshot.Entities.Add(new EntityState
            {
                Id = 91,
                Type = "projectile",
                X = 900f,
                Y = 410f,
                VX = -12.4f,
                VY = 3.1f,
                HasVelocity = true,
                HitRadius = 22f,
                TtlMs = 480,
                HasTtl = true
            });

            snapshot.Affordances.Add(new UiAffordance
            {
                Id = "btn_pause",
                Label = "Pause",
                X = 1180f,
                Y = 12f,
                Width = 100f,
                Height = 100f,
                Enabled = true
            });
        }

        private void Update()
        {
#if ENABLE_LEGACY_INPUT_MANAGER
            if (Input.GetKeyDown(KeyCode.M))
            {
                GameTesterTelemetry.Mark("manual_mark", "pressed M");
            }
#endif
        }
    }
}
