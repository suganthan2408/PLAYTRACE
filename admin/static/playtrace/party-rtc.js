(() => {
  const root = document.getElementById("party-rtc");
  if (!root) return;

  const status = document.getElementById("party-rtc-status");
  const startButton = document.getElementById("party-rtc-start");
  const stopButton = document.getElementById("party-rtc-stop");
  const cameraButton = document.getElementById("party-rtc-camera");
  const screenButton = document.getElementById("party-rtc-screen");
  const localVideo = document.getElementById("party-rtc-local");
  const remoteVideos = document.getElementById("party-rtc-remotes");
  const userId = Number(root.dataset.userId);
  const iceServers = JSON.parse(document.getElementById("party-ice-servers").textContent);
  const protocol = window.location.protocol === "https:" ? "wss" : "ws";
  const peers = new Map();
  let socket;
  let localStream;
  let screenTrack;
  let cameraEnabled = true;

  const setStatus = (message) => { status.textContent = message; };

  const sendSignal = (target, signal) => {
    if (socket?.readyState === WebSocket.OPEN) {
      socket.send(JSON.stringify({type: "signal", target, signal}));
    }
  };

  const createPeer = (peerId) => {
    let peer = peers.get(peerId);
    if (peer) return peer;

    const connection = new RTCPeerConnection({iceServers});
    peer = {connection, pendingCandidates: []};
    peers.set(peerId, peer);
    const video = document.createElement("video");
    video.autoplay = true;
    video.playsInline = true;
    video.className = "w-100 rounded bg-black";
    video.dataset.peerId = String(peerId);
    video.setAttribute("aria-label", `Party member ${peerId}`);
    remoteVideos.appendChild(video);

    const activeVideoTrack = screenTrack || localStream.getVideoTracks()[0];
    localStream.getAudioTracks().forEach((track) => connection.addTrack(track, localStream));
    if (activeVideoTrack) {
      const activeStream = screenTrack ? new MediaStream([screenTrack]) : localStream;
      connection.addTrack(activeVideoTrack, activeStream);
    }
    connection.addEventListener("icecandidate", (event) => {
      if (event.candidate) sendSignal(peerId, {type: "ice", ...event.candidate.toJSON()});
    });
    connection.addEventListener("track", (event) => {
      if (event.streams[0]) video.srcObject = event.streams[0];
    });
    connection.addEventListener("connectionstatechange", () => {
      if (connection.connectionState === "failed") {
        setStatus("Peer connection failed; check TURN/ICE network configuration.");
      }
    });
    peer.video = video;
    return peer;
  };

  const connectPeer = async (peerId) => {
    if (peerId === userId || !localStream || peers.has(peerId)) return;
    const peer = createPeer(peerId);
    if (userId < peerId) {
      const offer = await peer.connection.createOffer();
      await peer.connection.setLocalDescription(offer);
      sendSignal(peerId, {type: "offer", sdp: offer.sdp});
    }
  };

  const removePeer = (peerId) => {
    const peer = peers.get(peerId);
    if (!peer) return;
    peer.connection.close();
    peer.video.remove();
    peers.delete(peerId);
  };

  const flushCandidates = async (peer) => {
    for (const candidate of peer.pendingCandidates.splice(0)) {
      await peer.connection.addIceCandidate(candidate);
    }
  };

  const handleSignal = async (senderId, signal) => {
    const peer = createPeer(senderId);
    if (signal.type === "offer") {
      await peer.connection.setRemoteDescription({type: "offer", sdp: signal.sdp});
      await flushCandidates(peer);
      const answer = await peer.connection.createAnswer();
      await peer.connection.setLocalDescription(answer);
      sendSignal(senderId, {type: "answer", sdp: answer.sdp});
    } else if (signal.type === "answer") {
      await peer.connection.setRemoteDescription({type: "answer", sdp: signal.sdp});
      await flushCandidates(peer);
    } else if (signal.type === "ice") {
      const candidate = {
        candidate: signal.candidate,
        sdpMid: signal.sdpMid,
        sdpMLineIndex: signal.sdpMLineIndex,
        usernameFragment: signal.usernameFragment,
      };
      if (peer.connection.remoteDescription) {
        await peer.connection.addIceCandidate(candidate);
      } else {
        peer.pendingCandidates.push(candidate);
      }
    }
  };

  const stopMedia = () => {
    peers.forEach((peer) => peer.connection.close());
    peers.clear();
    remoteVideos.replaceChildren();
    if (socket && socket.readyState < WebSocket.CLOSING) socket.close();
    if (screenTrack) screenTrack.stop();
    if (localStream) localStream.getTracks().forEach((track) => track.stop());
    screenTrack = null;
    localStream = null;
    localVideo.srcObject = null;
    startButton.disabled = false;
    stopButton.disabled = true;
    cameraButton.disabled = true;
    screenButton.disabled = true;
    setStatus("Voice/video disconnected.");
  };

  startButton.addEventListener("click", async () => {
    startButton.disabled = true;
    try {
      localStream = await navigator.mediaDevices.getUserMedia({audio: true, video: true});
      localVideo.srcObject = localStream;
      socket = new WebSocket(`${protocol}://${window.location.host}/ws/parties/${root.dataset.roomId}/rtc/`);
      socket.addEventListener("open", () => {
        setStatus("Connected. Browser media is peer-to-peer; use headphones to reduce echo.");
        stopButton.disabled = false;
        cameraButton.disabled = false;
        screenButton.disabled = false;
      });
      socket.addEventListener("close", (event) => {
        if (event.code === 4429) setStatus("Voice/video supports up to six members; an SFU is required for larger rooms.");
        else if (event.code === 4403) setStatus("Voice/video is unavailable because the party closed or you left.");
        else if (event.code !== 1000) setStatus("Voice/video signaling disconnected.");
        if (localStream) stopMedia();
      });
      socket.addEventListener("error", () => setStatus("Could not connect to party signaling."));
      socket.addEventListener("message", async (event) => {
        try {
          const message = JSON.parse(event.data);
          if (message.type === "ready") {
            for (const peerId of message.peers) await connectPeer(peerId);
          } else if (message.type === "peer_joined") {
            await connectPeer(message.user_id);
          } else if (message.type === "peer_left") {
            removePeer(message.user_id);
          } else if (message.type === "signal") {
            await handleSignal(message.sender_id, message.signal);
          } else if (message.type === "room_closed") {
            stopMedia();
            setStatus("The party host closed this room.");
          }
        } catch (error) {
          setStatus(`Media signaling error: ${error.message}`);
        }
      });
    } catch (error) {
      startButton.disabled = false;
      setStatus(`Microphone/camera could not be started: ${error.message}`);
    }
  });

  stopButton.addEventListener("click", stopMedia);
  cameraButton.addEventListener("click", () => {
    cameraEnabled = !cameraEnabled;
    localStream.getVideoTracks().forEach((track) => { track.enabled = cameraEnabled; });
    cameraButton.textContent = cameraEnabled ? "Turn camera off" : "Turn camera on";
  });
  screenButton.addEventListener("click", async () => {
    if (screenTrack) {
      screenTrack.stop();
      return;
    }
    try {
      const screenStream = await navigator.mediaDevices.getDisplayMedia({video: true});
      screenTrack = screenStream.getVideoTracks()[0];
      localVideo.srcObject = screenStream;
      for (const peer of peers.values()) {
        const sender = peer.connection.getSenders().find((item) => item.track?.kind === "video");
        if (sender) await sender.replaceTrack(screenTrack);
      }
      screenTrack.addEventListener("ended", async () => {
        const cameraTrack = localStream?.getVideoTracks()[0];
        for (const peer of peers.values()) {
          const sender = peer.connection.getSenders().find((item) => item.track?.kind === "video");
          if (sender && cameraTrack) await sender.replaceTrack(cameraTrack);
        }
        screenTrack = null;
        localVideo.srcObject = localStream;
      }, {once: true});
      screenButton.textContent = "Stop screen sharing";
    } catch (error) {
      setStatus(`Screen sharing could not start: ${error.message}`);
    }
  });

  window.addEventListener("beforeunload", () => {
    peers.forEach((peer) => peer.connection.close());
    if (socket) socket.close();
  });
})();
