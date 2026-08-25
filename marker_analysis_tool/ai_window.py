import logging
import tempfile
import os
from PySide6 import QtCore, QtWidgets, QtGui

try:
    from PySide6 import QtWebEngineWidgets, QtWebChannel
    WEB_AVAILABLE = True
except ImportError:
    QtWebEngineWidgets = None
    QtWebChannel = None
    WEB_AVAILABLE = False

import plotly.express as px
import pandas as pd

_LOGGER = logging.getLogger(__name__)

class Bridge(QtCore.QObject):
    """Bridge for communication between JS and Python."""
    markerClicked = QtCore.Signal(int)

    @QtCore.Slot(int)
    def on_marker_clicked(self, original_index):
        """Called from JS when a point is clicked."""
        self.markerClicked.emit(original_index)

class AIWindow(QtWidgets.QDialog):
    # Signal to request a jump to a specific marker index
    request_jump = QtCore.Signal(int)
    # Signal to request navigation (prev/next similar)
    request_nav = QtCore.Signal(str) # "prev" or "next"
    # Signal to toggle vector navigation mode
    mode_toggled = QtCore.Signal(bool)
    # Signal emitted when window is closed
    closed = QtCore.Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Mapa Semantyczna AI")
        self.resize(450, 350) # Smaller size as requested
        self.setStyleSheet("background-color: #1e1e1e; color: #e0e0e0;")
        self._always_on_top = False
        
        # Main Layout
        self.main_layout = QtWidgets.QVBoxLayout(self)
        self.main_layout.setContentsMargins(0, 0, 0, 0)
        self.main_layout.setSpacing(0)
        
        # 1. Plot Area
        self.plot_container = QtWidgets.QWidget()
        self.plot_layout = QtWidgets.QVBoxLayout(self.plot_container)
        self.plot_layout.setContentsMargins(0, 0, 0, 0)
        
        if WEB_AVAILABLE:
            try:
                if QtWebEngineWidgets is None or QtWebChannel is None:
                    raise RuntimeError("QtWebEngineWidgets/QtWebChannel not available")
                self.webview = QtWebEngineWidgets.QWebEngineView()
                self.webview.page().setBackgroundColor(QtCore.Qt.GlobalColor.black)
                
                # Setup WebChannel
                self.channel = QtWebChannel.QWebChannel()
                self.bridge = Bridge()
                self.bridge.markerClicked.connect(self._on_bridge_marker_clicked)
                self.channel.registerObject("backend", self.bridge)
                self.webview.page().setWebChannel(self.channel)
                
                self.plot_layout.addWidget(self.webview)
                self.web_available = True
            except Exception as e:
                _LOGGER.error(f"Failed to initialize WebEngine: {e}")
                self.web_available = False
                self.label = QtWidgets.QLabel(f"Błąd inicjalizacji mapy:\n{e}")
                self.label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
                self.plot_layout.addWidget(self.label)
        else:
            self.web_available = False
            self.label = QtWidgets.QLabel("Brak modułu QtWebEngineWidgets/QtWebChannel.\nUpewnij się, że zainstalowano pełne PySide6.")
            self.label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
            self.plot_layout.addWidget(self.label)
            
        self.main_layout.addWidget(self.plot_container, stretch=1)
        
        # 2. Controls Area (Bottom Bar)
        self.controls_widget = QtWidgets.QWidget()
        self.controls_widget.setStyleSheet("background-color: #2d2d2d; border-top: 1px solid #3d3d3d;")
        self.controls_layout = QtWidgets.QHBoxLayout(self.controls_widget)
        self.controls_layout.setContentsMargins(15, 10, 15, 10)
        self.controls_layout.setSpacing(15)

        # Always-on-top toggle (red square)
        self.always_on_top_btn = QtWidgets.QPushButton("")
        self.always_on_top_btn.setCheckable(True)
        self.always_on_top_btn.setFixedSize(16, 16)
        self.always_on_top_btn.setToolTip("Zawsze na wierzchu")
        self.always_on_top_btn.setStyleSheet(
            "QPushButton {"
            "background-color: #5a0000; border: 1px solid #2d0000; border-radius: 2px; }"
            "QPushButton:checked {"
            "background-color: #ff3b30; border: 1px solid #ffffff; }"
        )
        self.always_on_top_btn.toggled.connect(self._toggle_always_on_top)
        
        # Toggle Button for "Vector Mode"
        self.vector_mode_btn = QtWidgets.QPushButton("Tryb Wektorowy (Strzałki)")
        self.vector_mode_btn.setCheckable(True)
        self.vector_mode_btn.setChecked(True) # Enabled by default when window is open
        self.vector_mode_btn.setStyleSheet("""
            QPushButton {
                background-color: #3d3d3d; border: 1px solid #555; 
                border-radius: 4px; padding: 8px 15px; color: white;
            }
            QPushButton:checked {
                background-color: #0078d4; border: 1px solid #005a9e;
            }
        """)
        self.vector_mode_btn.toggled.connect(self.mode_toggled.emit)
        
        # Navigation Buttons
        self.btn_prev = QtWidgets.QPushButton("← Poprzedni podobny")
        self.btn_next = QtWidgets.QPushButton("Następny podobny →")
        
        nav_style = """
            QPushButton {
                background-color: #404040; border: 1px solid #555; 
                border-radius: 4px; padding: 8px 15px; color: white; font-weight: bold;
            }
            QPushButton:hover { background-color: #505050; }
            QPushButton:pressed { background-color: #303030; }
        """
        self.btn_prev.setStyleSheet(nav_style)
        self.btn_next.setStyleSheet(nav_style)
        
        self.btn_prev.clicked.connect(lambda: self.request_nav.emit("prev"))
        self.btn_next.clicked.connect(lambda: self.request_nav.emit("next"))
        
        # Status Label
        self.status_label = QtWidgets.QLabel("Gotowy")
        self.status_label.setStyleSheet("color: #aaa; font-size: 11px;")
        
        self.controls_layout.addWidget(self.always_on_top_btn)
        self.controls_layout.addWidget(self.vector_mode_btn)
        self.controls_layout.addStretch()
        self.controls_layout.addWidget(self.btn_prev)
        self.controls_layout.addWidget(self.btn_next)
        self.controls_layout.addSpacing(20)
        # self.controls_layout.addWidget(self.status_label)
        
        self.main_layout.addWidget(self.controls_widget)

    def _on_bridge_marker_clicked(self, index):
        _LOGGER.info(f"Marker clicked in map: {index}")
        self.request_jump.emit(index)

    def _toggle_always_on_top(self, enabled: bool) -> None:
        flags = self.windowFlags()
        if enabled:
            flags |= QtCore.Qt.WindowType.WindowStaysOnTopHint
        else:
            flags &= ~QtCore.Qt.WindowType.WindowStaysOnTopHint
        self.setWindowFlags(flags)
        self.show()
        if enabled:
            self.raise_()

    def display_data(self, df: pd.DataFrame):
        """Generates and displays the Plotly 2D map."""
        if not self.web_available or df is None or df.empty:
            return

        try:
            self.status_label.setText("Generowanie wizualizacji...")
            
            # Use 'Viridis' or 'Plasma' or 'Turbo' for more color
            # Add size variation based on something? Or just uniform nice dots.
            # We use 'original_index' as custom_data to retrieve it on click.
            fig = px.scatter(
                df, 
                x='x', 
                y='y', 
                hover_name='text',
                render_mode='svg',
                hover_data={
                    'expanded': True, 
                    'x': False, 
                    'y': False, 
                    'original_index': False # Hidden from tooltip, passed in custom_data
                },
                custom_data=['original_index'],
                title='',
                template='plotly_dark',
                color='x', # Color by X position guarantees a gradient across the map
                color_continuous_scale='Turbo' # Very colorful
            )
            
            fig.update_traces(
                marker=dict(size=6, opacity=0.9, line=dict(width=1, color='white')),
                hovertemplate="<b>%{hovertext}</b><extra></extra>" 
                # customdata[1] assumes 'expanded' might be there. 
                # Actually px puts custom_data columns in order.
                # Let's simple check: 'text' is hover_name. 'expanded' is col 0 of custom_data, 'original_index' is col 1.
            )
            
            # Clean up the layout (remove axes)
            fig.update_layout(
                xaxis_visible=False, 
                yaxis_visible=False,
                margin=dict(l=10, r=10, t=10, b=10),
                paper_bgcolor='rgba(0,0,0,0)',
                plot_bgcolor='rgba(0,0,0,0)',
                showlegend=False,
                coloraxis_showscale=False # Hide the color bar
            )

            # Generate HTML div
            plot_div = fig.to_html(include_plotlyjs=True, full_html=False)
            
            # Custom HTML wrapper to inject QWebChannel and click handler
            # We explicitly need qwebchannel.js. 
            # PRO TIP: We can load it from qrc:///qtwebchannel/qwebchannel.js which is built-in in PySide6 WebEngine.
            
            html_content = f"""
            <!DOCTYPE html>
            <html>
            <head>
                <meta charset="utf-8">
                <style>
                    body {{ margin: 0; padding: 0; overflow: hidden; background-color: black; }}
                    .plotly-graph-div {{ height: 100vh !important; }}
                    #status {{
                        position: absolute;
                        top: 8px;
                        left: 8px;
                        z-index: 9999;
                        background: rgba(180, 0, 0, 0.85);
                        color: #fff;
                        padding: 6px 10px;
                        border-radius: 4px;
                        font-size: 12px;
                        display: none;
                    }}
                </style>
                <script src="qrc:///qtwebchannel/qwebchannel.js"></script>
            </head>
            <body>
                <div id="status"></div>
                {plot_div}
                
                <script>
                    var backend = null;
                    function setStatus(msg) {{
                        var el = document.getElementById('status');
                        if (!el) return;
                        if (msg) {{
                            el.textContent = msg;
                            el.style.display = 'block';
                        }} else {{
                            el.textContent = '';
                            el.style.display = 'none';
                        }}
                    }}

                    if (typeof QWebChannel === 'undefined') {{
                        setStatus('Brak QtWebChannel. Sprawdź instalację PySide6.');
                    }} else {{
                        new QWebChannel(qt.webChannelTransport, function(channel) {{
                            backend = channel.objects.backend;
                            if (!backend) {{
                                setStatus('Brak backendu WebChannel.');
                            }} else {{
                                setStatus('');
                            }}
                        }});
                    }}
                    
                    var plot = document.getElementsByClassName('plotly-graph-div')[0];
                    
                    plot.on('plotly_click', function(data){{
                        if (data.points.length > 0) {{
                            // Get the original_index from customdata
                            // plotly.express stores custom_data as array in points
                            var pt = data.points[0];
                            // customdata structure depends on how px built it.
                            // usually it matches the order in custom_data arg.
                            var originalIndex = pt.customdata[0]; 
                            
                            console.log("Clicked marker index: " + originalIndex);
                            
                            if (backend) {{
                                backend.on_marker_clicked(parseInt(originalIndex));
                            }} else {{
                                setStatus('Brak połączenia z backendem (klik).');
                            }}
                        }}
                    }});

                    setTimeout(function() {{
                        if (!backend) {{
                            setStatus('WebChannel nieaktywny. Klikanie może nie działać.');
                        }}
                    }}, 1500);
                </script>
            </body>
            </html>
            """
            
            # Write to temp file
            temp_dir = tempfile.gettempdir()
            file_path = os.path.join(temp_dir, "marker_sem_map.html")
            with open(file_path, "w", encoding="utf-8") as f:
                f.write(html_content)
                
            self.webview.load(QtCore.QUrl.fromLocalFile(file_path))
            self.status_label.setText(f"Wyświetlono {len(df)} punktów.")
            
        except Exception as e:
            _LOGGER.exception("Error creating plot")
            self.status_label.setText(f"Błąd wizualizacji: {str(e)}")

    def closeEvent(self, event: QtGui.QCloseEvent) -> None:
        self.closed.emit()
        super().closeEvent(event)
