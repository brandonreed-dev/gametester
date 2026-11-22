using System;
using System.Net;
using System.Net.Sockets;

namespace GameTester.Telemetry
{
    /// <summary>A sink for one framed protocol message.</summary>
    public interface ISender : IDisposable
    {
        void Send(byte[] buffer, int offset, int count);

        string Describe();
    }

    /// <summary>One JSON object per datagram. Loss is acceptable for state and perf.</summary>
    public sealed class UdpSender : ISender
    {
        private readonly UdpClient _client;
        private readonly IPEndPoint _endpoint;

        public UdpSender(string host, int port)
        {
            _client = new UdpClient();
            _client.Client.SendBufferSize = 256 * 1024;
            _endpoint = new IPEndPoint(Resolve(host), port);
        }

        public void Send(byte[] buffer, int offset, int count)
        {
            try
            {
                // Socket.SendTo is used instead of UdpClient.Send because the offset/count overload
                // does not exist on modern .NET (nor in Unity's .NET Standard 2.1 profile).
                _client.Client.SendTo(buffer, offset, count, SocketFlags.None, _endpoint);
            }
            catch (SocketException)
            {
                // A dropped datagram is expected behaviour on a lossy channel.
            }
            catch (ObjectDisposedException)
            {
            }
        }

        public string Describe()
        {
            return "udp://" + _endpoint;
        }

        public void Dispose()
        {
            try
            {
                _client.Close();
            }
            catch (ObjectDisposedException)
            {
            }
        }

        private static IPAddress Resolve(string host)
        {
            IPAddress address;
            if (IPAddress.TryParse(host, out address))
            {
                return address;
            }

            IPAddress[] addresses = Dns.GetHostAddresses(host);
            if (addresses.Length == 0)
            {
                throw new SocketException((int)SocketError.HostNotFound);
            }

            return addresses[0];
        }
    }

    /// <summary>Newline-delimited JSON. Reconnects lazily with a cooldown.</summary>
    public sealed class TcpSender : ISender
    {
        private const int ConnectTimeoutMs = 1000;
        private const long RetryCooldownTicks = 2 * TimeSpan.TicksPerSecond;

        private readonly string _host;
        private readonly int _port;
        private TcpClient _client;
        private NetworkStream _stream;
        private long _nextAttemptTicks;

        public TcpSender(string host, int port)
        {
            _host = host;
            _port = port;
        }

        public void Send(byte[] buffer, int offset, int count)
        {
            if (!EnsureConnected())
            {
                return;
            }

            try
            {
                _stream.Write(buffer, offset, count);
                _stream.WriteByte((byte)'\n');
                _stream.Flush();
            }
            catch (Exception)
            {
                Reset();
            }
        }

        public string Describe()
        {
            return "tcp://" + _host + ":" + _port;
        }

        public void Dispose()
        {
            Reset();
        }

        private bool EnsureConnected()
        {
            if (_stream != null)
            {
                return true;
            }

            if (DateTime.UtcNow.Ticks < _nextAttemptTicks)
            {
                return false;
            }

            try
            {
                TcpClient client = new TcpClient();
                client.NoDelay = true;
                if (!client.ConnectAsync(_host, _port).Wait(ConnectTimeoutMs))
                {
                    client.Close();
                    ScheduleRetry();
                    return false;
                }

                _client = client;
                _stream = client.GetStream();
                return true;
            }
            catch (Exception)
            {
                ScheduleRetry();
                return false;
            }
        }

        private void ScheduleRetry()
        {
            _nextAttemptTicks = DateTime.UtcNow.Ticks + RetryCooldownTicks;
        }

        private void Reset()
        {
            try
            {
                if (_stream != null)
                {
                    _stream.Dispose();
                }
            }
            catch (Exception)
            {
            }

            try
            {
                if (_client != null)
                {
                    _client.Close();
                }
            }
            catch (Exception)
            {
            }

            _stream = null;
            _client = null;
            ScheduleRetry();
        }
    }
}
