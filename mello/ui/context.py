"""
Render Context - Bundles all state needed for rendering.
"""
from dataclasses import dataclass, field
from typing import Optional, List

from ..models import CatalogItem, MenuState, NowPlaying
from ..managers.bluetooth import BluetoothDevice
from ..managers.track_cover import TrackCover


@dataclass
class RenderContext:
    """All state needed to render a frame."""
    items: List[CatalogItem]
    selected_index: int
    now_playing: NowPlaying
    scroll_x: float
    drag_offset: float
    dragging: bool
    is_sleeping: bool
    volume_index: int
    delete_mode_id: Optional[str]
    pressed_button: Optional[str]
    is_loading: bool
    is_playing: bool  # What to show for play/pause button
    pending_focus_uri: Optional[str] = None
    requested_focus_uri: Optional[str] = None
    play_in_progress: bool = False
    toast_message: Optional[str] = None
    track_cover: Optional[TrackCover] = None   # the playing playlist's current song
    menu_state: MenuState = MenuState.CLOSED
    menu_known_networks: List[str] = field(default_factory=list)
    menu_current_network: Optional[str] = None
    menu_wifi_join_failed: Optional[str] = None   # picked on the phone, could not join
    menu_wifi_joining: Optional[str] = None       # picked on the phone, still joining
    menu_wifi_join_wrong_password: bool = False   # the router turned the password down
    menu_spotify_items: List[tuple] = field(default_factory=list)
    menu_spotify_prompt: bool = False        # opened by itself: hold to close, no close button
    menu_prompt_hold_progress: float = 0.0
    menu_prompt_title: str = ''
    menu_prompt_benefits: tuple = ()
    menu_prompt_button: str = ''
    menu_prompt_hint: str = ''
    home_connect_spotify: bool = False       # new Mello, online: the home screen asks to connect Spotify
    home_lines: tuple = ()                   # ...with these lines under the logo
    menu_spotify_menu_items: List[tuple] = field(default_factory=list)   # Settings > Spotify
    spotify_needs_pairing: bool = False      # new player is on but Mello was never chosen in Spotify
    menu_spotify_switching: bool = False     # the speaker is changing engines right now
    report_answer: Optional[str] = None      # answer being held on the error report question
    error_reports: Optional[bool] = None     # Settings button; None = not shown
    auto_pause_minutes: int = 30
    progress_expiry_hours: int = 96
    app_version_label: str = ''
    bt_connected: bool = False          # A BT audio device is connected
    bt_audio_active: bool = False       # Audio is routed to BT (headphone icon purple)
    bt_connected_name: Optional[str] = None
    bt_paired_devices: List[BluetoothDevice] = field(default_factory=list)
    bt_discovered_devices: List[BluetoothDevice] = field(default_factory=list)
    bt_scanning: bool = False
    bt_pairing_mac: Optional[str] = None
    volume_levels: list = field(default_factory=list)  # For volume settings screen
    menu_scroll_offset: int = 0
    reset_confirm_pending: bool = False
    update_label: str = 'Check for updates'
    has_network: bool = True

