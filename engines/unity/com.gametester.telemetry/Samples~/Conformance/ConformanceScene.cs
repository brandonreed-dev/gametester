using GameTester.Telemetry;
using UnityEngine;

namespace GameTester.Samples
{
    /// <summary>
    /// A known-signal scene for the conformance suite. Drop it on an empty GameObject in an otherwise
    /// empty scene; it builds its own camera and objects.
    ///
    /// Signals:
    ///  * a cyan target moving on a triangle wave at a known speed  -> tracker velocity accuracy
    ///  * an orange orbiter with a known angular velocity            -> second track, known kinematics
    ///  * a full-screen white flash every few seconds                -> tap-to-photon latency probes
    ///  * a tap changes the frame border and emits a mark            -> input echo + visible response
    ///
    /// World units equal screen pixels: the camera is orthographic with size = Screen.height / 2, so
    /// screen pixel = (world.x + W/2, H/2 - world.y). Telemetry reports player/entity positions in
    /// those guest pixels, exactly as the protocol requires.
    /// </summary>
    [AddComponentMenu("GameTester/Conformance Scene")]
    public sealed class ConformanceScene : MonoBehaviour, IStateProvider
    {
        [Header("Target")]
        [Tooltip("Horizontal speed of the cyan target in screen pixels per second.")]
        public float TargetSpeedPx = 320f;

        [Tooltip("Margin from the screen edges in pixels.")]
        public float MarginPx = 120f;

        [Tooltip("Target size in pixels.")]
        public float TargetSizePx = 28f;

        [Header("Orbiter")]
        public float OrbitRadiusPx = 220f;
        public float OrbitDegreesPerSecond = 90f;
        public float OrbiterSizePx = 20f;

        [Header("Flash")]
        public float FlashPeriodSeconds = 3f;
        public float FlashDurationSeconds = 0.12f;

        private Camera _camera;
        private Transform _target;
        private Transform _orbiter;
        private SpriteRenderer _flash;
        private SpriteRenderer _border;

        private float _startTime;
        private int _tapCount;
        private bool _wasFlashing;
        private float _lastFlashMarkTime = -1f;
        private Vector2Int _screen;

        private GUIStyle _hudStyle;
        private GUIStyle _bigStyle;

        private void Awake()
        {
            _startTime = (float)Time.realtimeSinceStartupAsDouble;
            EnsureScreen();
            BuildCamera();
            BuildObjects();
        }

        private void OnEnable()
        {
            GameTesterTelemetry.RegisterProvider(this);
        }

        private void OnDisable()
        {
            GameTesterTelemetry.RegisterProvider(null);
        }

        private void OnDestroy()
        {
            if (_target != null)
            {
                Destroy(_target.gameObject);
            }

            if (_orbiter != null)
            {
                Destroy(_orbiter.gameObject);
            }

            if (_flash != null)
            {
                Destroy(_flash.gameObject);
            }

            if (_border != null)
            {
                Destroy(_border.gameObject);
            }
        }

        private void EnsureScreen()
        {
            if (Screen.width != _screen.x || Screen.height != _screen.y)
            {
                _screen = new Vector2Int(Screen.width, Screen.height);
            }
        }

        private void BuildCamera()
        {
            _camera = Camera.main;
            if (_camera == null)
            {
                GameObject host = new GameObject("Conformance Camera");
                host.tag = "MainCamera";
                _camera = host.AddComponent<Camera>();
            }

            _camera.orthographic = true;
            _camera.orthographicSize = _screen.y / 2f;
            _camera.transform.position = new Vector3(0f, 0f, -10f);
            _camera.clearFlags = CameraClearFlags.SolidColor;
            _camera.backgroundColor = new Color(0.06f, 0.07f, 0.09f, 1f);
        }

        private void BuildObjects()
        {
            Sprite sprite = MakeSprite();

            _border = MakeQuad("Border", sprite, new Color(0.16f, 0.18f, 0.22f), -10);
            _border.transform.localScale = new Vector3(_screen.x, _screen.y, 1f);

            _target = MakeQuad("Target", sprite, new Color(0.20f, 0.85f, 0.95f), 10).transform;
            _target.localScale = new Vector3(TargetSizePx, TargetSizePx, 1f);

            _orbiter = MakeQuad("Orbiter", sprite, new Color(0.95f, 0.62f, 0.18f), 10).transform;
            _orbiter.localScale = new Vector3(OrbiterSizePx, OrbiterSizePx, 1f);

            _flash = MakeQuad("Flash", sprite, new Color(1f, 1f, 1f, 0f), 100);
            _flash.transform.localScale = new Vector3(_screen.x, _screen.y, 1f);
        }

        private SpriteRenderer MakeQuad(string name, Sprite sprite, Color color, int sortingOrder)
        {
            GameObject host = new GameObject(name);
            SpriteRenderer renderer = host.AddComponent<SpriteRenderer>();
            renderer.sprite = sprite;
            renderer.color = color;
            renderer.sortingOrder = sortingOrder;
            return renderer;
        }

        private static Sprite MakeSprite()
        {
            Texture2D texture = new Texture2D(1, 1, TextureFormat.RGBA32, false);
            texture.SetPixel(0, 0, Color.white);
            texture.Apply();
            texture.hideFlags = HideFlags.HideAndDontSave;
            return Sprite.Create(texture, new Rect(0f, 0f, 1f, 1f), new Vector2(0.5f, 0.5f), 1f);
        }

        // -- simulation -----------------------------------------------------------------

        private float _targetX;
        private float _targetVx;
        private float _orbiterX;
        private float _orbiterY;
        private float _orbiterVx;
        private float _orbiterVy;

        private void Update()
        {
            EnsureScreen();
            if (_camera != null)
            {
                _camera.orthographicSize = _screen.y / 2f;
            }

            float t = (float)Time.realtimeSinceStartupAsDouble - _startTime;
            UpdateTarget(t);
            UpdateOrbiter(t);
            UpdateFlash(t);
            HandleTap();

            if (_border != null)
            {
                _border.color = Color.Lerp(_border.color, new Color(0.16f, 0.18f, 0.22f), Time.deltaTime * 1.5f);
            }
        }

        private void UpdateTarget(float t)
        {
            float half = _screen.x / 2f;
            float span = Mathf.Max(1f, _screen.x - 2f * MarginPx);
            float phase = Mathf.Repeat(t * TargetSpeedPx, 2f * span);
            bool forward = phase <= span;
            float offset = forward ? phase : 2f * span - phase;

            _targetX = -half + MarginPx + offset;
            _targetVx = forward ? TargetSpeedPx : -TargetSpeedPx;
            _target.position = new Vector3(_targetX, 0f, 0f);
        }

        private void UpdateOrbiter(float t)
        {
            float omega = OrbitDegreesPerSecond * Mathf.Deg2Rad;
            float angle = omega * t;
            float centerY = -_screen.y * 0.15f;

            _orbiterX = Mathf.Cos(angle) * OrbitRadiusPx;
            _orbiterY = centerY + Mathf.Sin(angle) * OrbitRadiusPx;
            _orbiterVx = -Mathf.Sin(angle) * OrbitRadiusPx * omega;
            _orbiterVy = Mathf.Cos(angle) * OrbitRadiusPx * omega;
            _orbiter.position = new Vector3(_orbiterX, _orbiterY, 0f);
        }

        private void UpdateFlash(float t)
        {
            bool flashing = FlashPeriodSeconds > 0f
                && Mathf.Repeat(t, FlashPeriodSeconds) < FlashDurationSeconds;

            Color color = _flash.color;
            color.a = flashing ? 0.85f : 0f;
            _flash.color = color;

            if (flashing && !_wasFlashing)
            {
                _lastFlashMarkTime = t;
                GameTesterTelemetry.Mark("flash_start", "t=" + t.ToString("0.00"));
            }

            _wasFlashing = flashing;
        }

        private void HandleTap()
        {
            bool down = false;
#if ENABLE_LEGACY_INPUT_MANAGER
            if (Input.touchCount > 0 && Input.GetTouch(0).phase == TouchPhase.Began)
            {
                down = true;
            }

            if (Input.GetMouseButtonDown(0))
            {
                down = true;
            }
#endif
            if (!down)
            {
                return;
            }

            _tapCount++;
            if (_border != null)
            {
                _border.color = new Color(0.35f, 0.85f, 0.45f);
            }

            GameTesterTelemetry.Mark("tap_received", "count=" + _tapCount);
        }

        // -- telemetry ------------------------------------------------------------------

        public void FillCapabilities(Capabilities capabilities)
        {
            capabilities.Entities = true;
            capabilities.EntityVelocity = true;
            capabilities.EntityHitbox = true;
            capabilities.UiAffordances = true;
            capabilities.FrameTiming = true;
            capabilities.InputEcho = true;
            capabilities.Marks = true;
            capabilities.MaxEntities = 8;
        }

        public void FillState(StateSnapshot snapshot)
        {
            float halfX = _screen.x / 2f;
            float halfY = _screen.y / 2f;

            snapshot.Scene = "conformance";
            snapshot.Screen = "conformance";
            snapshot.State = _flash != null && _flash.color.a > 0.1f ? "flash" : "steady";

            snapshot.Player.X = _targetX + halfX;
            snapshot.Player.Y = halfY;
            snapshot.Player.VX = _targetVx;
            snapshot.Player.VY = 0f;
            snapshot.Player.HasVelocity = true;
            snapshot.Player.Hp = 100f;
            snapshot.Player.Gold = _tapCount;
            snapshot.Player.HasGold = true;

            snapshot.Entities.Add(new EntityState
            {
                Id = 2,
                Type = "orbiter",
                X = _orbiterX + halfX,
                Y = halfY - _orbiterY,
                VX = _orbiterVx,
                VY = -_orbiterVy,
                HasVelocity = true,
                HitRadius = OrbiterSizePx / 2f
            });

            snapshot.Affordances.Add(new UiAffordance
            {
                Id = "tap_area",
                Label = "Tap",
                X = halfX * 0.5f,
                Y = halfY * 1.6f,
                Width = halfX,
                Height = halfY * 0.3f,
                Enabled = true
            });
        }

        // -- HUD ------------------------------------------------------------------------

        private void OnGUI()
        {
            if (_hudStyle == null)
            {
                _hudStyle = new GUIStyle(GUI.skin.label);
                _hudStyle.fontSize = 20;

                _bigStyle = new GUIStyle(GUI.skin.label);
                _bigStyle.fontSize = 44;
                _bigStyle.alignment = TextAnchor.UpperRight;
            }

            float t = (float)Time.realtimeSinceStartupAsDouble - _startTime;
            bool flashing = _flash != null && _flash.color.a > 0.1f;

            GUI.color = Color.white;
            GUI.Label(
                new Rect(16f, 12f, 900f, 28f),
                "conformance  t=" + t.ToString("0.00") + "s  taps=" + _tapCount,
                _hudStyle);
            GUI.Label(
                new Rect(16f, 40f, 900f, 28f),
                "target px=(" + (_targetX + _screen.x / 2f).ToString("0") + ","
                + (_screen.y / 2f).ToString("0") + ")  vx="
                + _targetVx.ToString("0") + "px/s",
                _hudStyle);
            GUI.Label(
                new Rect(16f, 68f, 900f, 28f),
                "screen=" + _screen.x + "x" + _screen.y + "  flash=" + (flashing ? "ON" : "off"),
                _hudStyle);
            GUI.Label(new Rect(_screen.x - 420f, 12f, 400f, 60f), t.ToString("0.00"), _bigStyle);
        }
    }
}

