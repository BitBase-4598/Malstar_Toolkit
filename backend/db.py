from config import SCHEMA_VERSION, UPLOAD_DIR
from db_engine import (
    DatabaseError,
    IntegrityError,
    OperationalError,
    connect,
    has_column,
    pk_autoincrement,
    table_columns,
    table_exists,
    using_postgres,
)
from util import letters_only


def get_connection():
    return connect()


def fts_ready(conn, sqlite_name, table, column="SearchTsv"):
    if using_postgres():
        return has_column(conn, table, column)
    return table_exists(conn, sqlite_name)


def _sql(text):
    return text.replace("INTEGER PRIMARY KEY AUTOINCREMENT", pk_autoincrement())


def _create_tables(conn):
    conn.execute(_sql("""
        CREATE TABLE IF NOT EXISTS CustomerRemarks (
            ID INTEGER PRIMARY KEY AUTOINCREMENT,
            CTRLOrgcode TEXT NOT NULL,
            Customer TEXT NOT NULL,
            CustomerLetters TEXT NOT NULL DEFAULT '',
            Remark1 TEXT NOT NULL DEFAULT '',
            Remark2 TEXT NOT NULL DEFAULT '',
            Remark3 TEXT NOT NULL DEFAULT '',
            CreateTime TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UpdateTime TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (CTRLOrgcode, Customer)
        )
    """))
    columns = table_columns(conn, "CustomerRemarks")
    if "CustomerLetters" not in columns and "customerletters" not in columns:
        conn.execute(
            "ALTER TABLE CustomerRemarks "
            "ADD COLUMN CustomerLetters TEXT NOT NULL DEFAULT ''"
        )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_customer_remarks_orgcode "
        "ON CustomerRemarks (CTRLOrgcode)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_customer_remarks_customer "
        "ON CustomerRemarks (Customer)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_customer_remarks_letters "
        "ON CustomerRemarks (CustomerLetters)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_customer_remarks_updated "
        "ON CustomerRemarks (UpdateTime DESC, ID DESC)"
    )
    conn.execute("""
        CREATE TABLE IF NOT EXISTS ActivityLogs (
            ID INTEGER PRIMARY KEY AUTOINCREMENT,
            Timestamp TEXT NOT NULL,
            Action TEXT NOT NULL,
            Detail TEXT NOT NULL DEFAULT '',
            ClientIP TEXT NOT NULL DEFAULT '',
            EventId TEXT NOT NULL DEFAULT '',
            RequestId TEXT NOT NULL DEFAULT '',
            Module TEXT NOT NULL DEFAULT '',
            ActionCode TEXT NOT NULL DEFAULT '',
            Outcome TEXT NOT NULL DEFAULT '',
            Severity TEXT NOT NULL DEFAULT '',
            ResourceType TEXT NOT NULL DEFAULT '',
            ResourceId TEXT NOT NULL DEFAULT '',
            Summary TEXT NOT NULL DEFAULT '',
            UserAgent TEXT NOT NULL DEFAULT ''
        )
    """)
    _ensure_activity_log_columns(conn)
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_activity_logs_time ON ActivityLogs (Timestamp DESC, ID DESC)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_activity_logs_outcome "
        "ON ActivityLogs (Outcome, Timestamp DESC, ID DESC)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_activity_logs_module "
        "ON ActivityLogs (Module, Timestamp DESC, ID DESC)"
    )
    conn.execute("""
        CREATE TABLE IF NOT EXISTS ToolkitFiles (
            ID INTEGER PRIMARY KEY AUTOINCREMENT,
            OriginalName TEXT NOT NULL,
            StoredName TEXT NOT NULL UNIQUE,
            Kind TEXT NOT NULL,
            Size INTEGER NOT NULL DEFAULT 0,
            UploadedAt TEXT NOT NULL,
            UpdatedAt TEXT NOT NULL
        )
    """)
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_toolkit_files_name ON ToolkitFiles (OriginalName)"
    )
    conn.execute("""
        CREATE TABLE IF NOT EXISTS Sops (
            ID INTEGER PRIMARY KEY AUTOINCREMENT,
            Title TEXT NOT NULL,
            Purpose TEXT NOT NULL DEFAULT '',
            Owner TEXT NOT NULL DEFAULT '',
            Revision TEXT NOT NULL DEFAULT '',
            Status TEXT NOT NULL DEFAULT 'draft',
            CreatedAt TEXT NOT NULL,
            UpdatedAt TEXT NOT NULL
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_sops_title ON Sops (Title)")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS SopSteps (
            ID INTEGER PRIMARY KEY AUTOINCREMENT,
            SopID INTEGER NOT NULL,
            StepNumber INTEGER NOT NULL,
            Instruction TEXT NOT NULL DEFAULT '',
            FOREIGN KEY (SopID) REFERENCES Sops(ID) ON DELETE CASCADE
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_sop_steps_sop ON SopSteps (SopID, StepNumber)")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS SopAttachments (
            SopID INTEGER NOT NULL,
            FileID INTEGER NOT NULL,
            PRIMARY KEY (SopID, FileID),
            FOREIGN KEY (SopID) REFERENCES Sops(ID) ON DELETE CASCADE,
            FOREIGN KEY (FileID) REFERENCES ToolkitFiles(ID)
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS LeavePlans (
            ID INTEGER PRIMARY KEY AUTOINCREMENT,
            LeaveDate TEXT NOT NULL,
            Person TEXT NOT NULL,
            LeaveType TEXT NOT NULL DEFAULT 'annual',
            Status TEXT NOT NULL DEFAULT 'planned',
            Remark TEXT NOT NULL DEFAULT '',
            CreatedAt TEXT NOT NULL,
            UpdatedAt TEXT NOT NULL,
            UNIQUE (Person, LeaveDate)
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_leave_plans_date ON LeavePlans (LeaveDate)")
    _ensure_leave_plan_columns(conn)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS LeavePeople (
            ID INTEGER PRIMARY KEY AUTOINCREMENT,
            Email TEXT NOT NULL DEFAULT '',
            Name TEXT NOT NULL UNIQUE
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_leave_people_email ON LeavePeople (Email)")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS DashboardMeta (
            ID INTEGER PRIMARY KEY CHECK (ID = 1),
            Filename TEXT NOT NULL DEFAULT '',
            UploadedAt TEXT NOT NULL DEFAULT '',
            RowCount INTEGER NOT NULL DEFAULT 0
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS DashboardBookings (
            ID INTEGER PRIMARY KEY AUTOINCREMENT,
            OrderNumber TEXT NOT NULL DEFAULT '',
            ShipmentNumber TEXT NOT NULL DEFAULT '',
            MessageId TEXT NOT NULL DEFAULT '',
            ReportDate TEXT NOT NULL DEFAULT '',
            EmailReceived TEXT NOT NULL DEFAULT '',
            EmailStatus TEXT NOT NULL DEFAULT '',
            HandledBy TEXT NOT NULL DEFAULT '',
            HandlingTime TEXT NOT NULL DEFAULT '',
            BookingConvertedTime TEXT NOT NULL DEFAULT '',
            Subject TEXT NOT NULL DEFAULT '',
            Mailbox TEXT NOT NULL DEFAULT '',
            HandleWaitMinutes INTEGER,
            ProcessMinutes INTEGER
        )
    """)
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_dashboard_bookings_date ON DashboardBookings (ReportDate)"
    )
    conn.execute("""
        CREATE TABLE IF NOT EXISTS DashboardHandlerRoster (
            ID INTEGER PRIMARY KEY CHECK (ID = 1),
            Names TEXT NOT NULL DEFAULT ''
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS DashboardReportSchedule (
            ID INTEGER PRIMARY KEY CHECK (ID = 1),
            DailyEnabled INTEGER NOT NULL DEFAULT 0,
            MonthlyEnabled INTEGER NOT NULL DEFAULT 0,
            SendHour INTEGER NOT NULL DEFAULT 8,
            Recipients TEXT NOT NULL DEFAULT '',
            LastDailySent TEXT NOT NULL DEFAULT '',
            LastMonthlySent TEXT NOT NULL DEFAULT ''
        )
    """)
    conn.execute("DROP TABLE IF EXISTS NonModRows")
    conn.execute("DROP TABLE IF EXISTS NonModUploads")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS RagChunks (
            ID INTEGER PRIMARY KEY AUTOINCREMENT,
            SourceType TEXT NOT NULL,
            SourceID INTEGER NOT NULL,
            Title TEXT NOT NULL DEFAULT '',
            Locator TEXT NOT NULL DEFAULT '',
            Body TEXT NOT NULL DEFAULT '',
            UpdatedAt TEXT NOT NULL
        )
    """)
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_rag_chunks_source ON RagChunks (SourceType, SourceID)"
    )
    conn.execute("""
        CREATE TABLE IF NOT EXISTS RagIndexState (
            ID INTEGER PRIMARY KEY CHECK (ID = 1),
            LastIndexedAt TEXT NOT NULL DEFAULT '',
            ChunkCount INTEGER NOT NULL DEFAULT 0
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS Cases (
            ID INTEGER PRIMARY KEY AUTOINCREMENT,
            Status TEXT NOT NULL DEFAULT 'pending_review',
            StartTime TEXT NOT NULL DEFAULT '',
            CompletionTime TEXT NOT NULL DEFAULT '',
            Email TEXT NOT NULL DEFAULT '',
            Name TEXT NOT NULL DEFAULT '',
            HBL TEXT NOT NULL DEFAULT '',
            BookingOrderId TEXT NOT NULL DEFAULT '',
            ShipmentNumber TEXT NOT NULL DEFAULT '',
            WronglyIdentified TEXT NOT NULL DEFAULT '',
            Incorrect TEXT NOT NULL DEFAULT '',
            Corrected TEXT NOT NULL DEFAULT '',
            CauseOfError TEXT NOT NULL DEFAULT '',
            ReceivedDate TEXT NOT NULL DEFAULT '',
            AdjustedHBL TEXT NOT NULL DEFAULT '',
            GscPic TEXT NOT NULL DEFAULT '',
            Week TEXT NOT NULL DEFAULT '',
            Date TEXT NOT NULL DEFAULT '',
            Category TEXT NOT NULL DEFAULT '',
            Description TEXT NOT NULL DEFAULT '',
            Action TEXT NOT NULL DEFAULT '',
            CreatedAt TEXT NOT NULL,
            UpdatedAt TEXT NOT NULL
        )
    """)
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_cases_status ON Cases (Status, UpdatedAt DESC, ID DESC)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_cases_hbl ON Cases (HBL)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_cases_booking ON Cases (BookingOrderId)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_cases_shipment ON Cases (ShipmentNumber)"
    )
    conn.execute("""
        CREATE TABLE IF NOT EXISTS CaseFiles (
            ID INTEGER PRIMARY KEY AUTOINCREMENT,
            CaseID INTEGER NOT NULL,
            OriginalName TEXT NOT NULL,
            StoredName TEXT NOT NULL UNIQUE,
            Kind TEXT NOT NULL,
            Size INTEGER NOT NULL DEFAULT 0,
            UploadedAt TEXT NOT NULL,
            FOREIGN KEY (CaseID) REFERENCES Cases(ID) ON DELETE CASCADE
        )
    """)
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_case_files_case ON CaseFiles (CaseID, ID DESC)"
    )
    create_lcl_shipments_table(conn)
    create_lcl_indexes(conn)
    ensure_lcl_shipment_id_unique(conn)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS LclImportMeta (
            ID INTEGER PRIMARY KEY CHECK (ID = 1),
            Filename TEXT NOT NULL DEFAULT '',
            ImportedAt TEXT NOT NULL DEFAULT '',
            ExportCount INTEGER NOT NULL DEFAULT 0,
            ImportCount INTEGER NOT NULL DEFAULT 0
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS IcbStations (
            ID INTEGER PRIMARY KEY AUTOINCREMENT,
            Country TEXT NOT NULL DEFAULT '',
            Location TEXT NOT NULL DEFAULT '',
            Branch TEXT NOT NULL DEFAULT '',
            Unloco TEXT NOT NULL DEFAULT '',
            GroupCode TEXT NOT NULL DEFAULT '',
            GroupName TEXT NOT NULL DEFAULT '',
            AgentCode TEXT NOT NULL DEFAULT '',
            IcbCode TEXT NOT NULL DEFAULT '',
            Notes TEXT NOT NULL DEFAULT '',
            Direction TEXT NOT NULL DEFAULT ''
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_icb_country ON IcbStations (Country)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_icb_branch ON IcbStations (Branch)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_icb_unloco ON IcbStations (Unloco)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_icb_agent ON IcbStations (AgentCode)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_icb_code ON IcbStations (IcbCode)")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_icb_list ON IcbStations (Country, Location, Branch, ID)"
    )
    _ensure_icb_fts(conn)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS IcbImportMeta (
            ID INTEGER PRIMARY KEY CHECK (ID = 1),
            Filename TEXT NOT NULL DEFAULT '',
            ImportedAt TEXT NOT NULL DEFAULT '',
            RowCount INTEGER NOT NULL DEFAULT 0
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS Unlocodes (
            ID INTEGER PRIMARY KEY AUTOINCREMENT,
            PortName TEXT NOT NULL DEFAULT '',
            UnCode TEXT NOT NULL DEFAULT '',
            CountryCode TEXT NOT NULL DEFAULT '',
            CountryName TEXT NOT NULL DEFAULT '',
            Category TEXT NOT NULL DEFAULT '',
            Flags TEXT NOT NULL DEFAULT '[]',
            SearchText TEXT NOT NULL DEFAULT ''
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_unloco_code ON Unlocodes (UnCode)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_unloco_country ON Unlocodes (CountryCode)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_unloco_search ON Unlocodes (SearchText)")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_unloco_list "
        "ON Unlocodes (CountryCode, PortName, UnCode, ID)"
    )
    _ensure_unlocodes_fts(conn)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS UnlocoImportMeta (
            ID INTEGER PRIMARY KEY CHECK (ID = 1),
            Filename TEXT NOT NULL DEFAULT '',
            ImportedAt TEXT NOT NULL DEFAULT '',
            RowCount INTEGER NOT NULL DEFAULT 0
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS DeLclRecords (
            ID INTEGER PRIMARY KEY AUTOINCREMENT,
            Consignee TEXT NOT NULL DEFAULT '',
            ConsigneeName TEXT NOT NULL DEFAULT '',
            OrgaCode TEXT NOT NULL DEFAULT '',
            Remark TEXT NOT NULL DEFAULT '',
            Senator TEXT NOT NULL DEFAULT '',
            DeliveryAgent TEXT NOT NULL DEFAULT '',
            SearchText TEXT NOT NULL DEFAULT ''
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_delcl_orga ON DeLclRecords (OrgaCode)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_delcl_search ON DeLclRecords (SearchText)")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_delcl_list "
        "ON DeLclRecords (Senator, ConsigneeName, OrgaCode, ID)"
    )
    conn.execute("""
        CREATE TABLE IF NOT EXISTS DeLclImportMeta (
            ID INTEGER PRIMARY KEY CHECK (ID = 1),
            Filename TEXT NOT NULL DEFAULT '',
            ImportedAt TEXT NOT NULL DEFAULT '',
            RowCount INTEGER NOT NULL DEFAULT 0
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS DeBoschRecords (
            ID INTEGER PRIMARY KEY AUTOINCREMENT,
            FullName TEXT NOT NULL DEFAULT '',
            Address1 TEXT NOT NULL DEFAULT '',
            Unloco TEXT NOT NULL DEFAULT '',
            OrganizationCode TEXT NOT NULL DEFAULT '',
            BeCode TEXT NOT NULL DEFAULT '',
            CmdCode TEXT NOT NULL DEFAULT '',
            BpCode TEXT NOT NULL DEFAULT '',
            City TEXT NOT NULL DEFAULT '',
            Postcode TEXT NOT NULL DEFAULT '',
            SearchText TEXT NOT NULL DEFAULT ''
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_debosch_org ON DeBoschRecords (OrganizationCode)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_debosch_search ON DeBoschRecords (SearchText)")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_debosch_list "
        "ON DeBoschRecords (FullName, OrganizationCode, ID)"
    )
    conn.execute("""
        CREATE TABLE IF NOT EXISTS DeBoschImportMeta (
            ID INTEGER PRIMARY KEY CHECK (ID = 1),
            Filename TEXT NOT NULL DEFAULT '',
            ImportedAt TEXT NOT NULL DEFAULT '',
            RowCount INTEGER NOT NULL DEFAULT 0
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS GcaBookings (
            ID INTEGER PRIMARY KEY AUTOINCREMENT,
            BookingDate TEXT NOT NULL DEFAULT '',
            SequenceNo TEXT NOT NULL DEFAULT '',
            OrderId TEXT NOT NULL DEFAULT '',
            BookingId TEXT NOT NULL DEFAULT '',
            Name TEXT NOT NULL DEFAULT '',
            Status TEXT NOT NULL DEFAULT '',
            Remark TEXT NOT NULL DEFAULT '',
            Uid TEXT NOT NULL DEFAULT '',
            Scm TEXT NOT NULL DEFAULT '',
            Hbl TEXT NOT NULL DEFAULT '',
            HblKey TEXT NOT NULL DEFAULT '',
            Lane TEXT NOT NULL DEFAULT '',
            Branch TEXT NOT NULL DEFAULT '',
            Category TEXT NOT NULL DEFAULT '',
            IsAi INTEGER NOT NULL DEFAULT 0
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_gca_bookings_date ON GcaBookings (BookingDate)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_gca_bookings_lane ON GcaBookings (Lane)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_gca_bookings_hbl ON GcaBookings (HblKey)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_gca_bookings_branch ON GcaBookings (Branch)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_gca_bookings_status ON GcaBookings (Status)")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS GcaFeedback (
            ID INTEGER PRIMARY KEY AUTOINCREMENT,
            Hbl TEXT NOT NULL DEFAULT '',
            HblKey TEXT NOT NULL DEFAULT '',
            AdjustedHbl TEXT NOT NULL DEFAULT '',
            WronglyIdentified TEXT NOT NULL DEFAULT '',
            Incorrect TEXT NOT NULL DEFAULT '',
            Corrected TEXT NOT NULL DEFAULT '',
            Cause TEXT NOT NULL DEFAULT '',
            GscPic TEXT NOT NULL DEFAULT '',
            Category TEXT NOT NULL DEFAULT '',
            Description TEXT NOT NULL DEFAULT '',
            Action TEXT NOT NULL DEFAULT '',
            FeedbackDate TEXT NOT NULL DEFAULT '',
            Week TEXT NOT NULL DEFAULT '',
            Email TEXT NOT NULL DEFAULT '',
            Name TEXT NOT NULL DEFAULT '',
            Lane TEXT NOT NULL DEFAULT ''
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_gca_feedback_hbl ON GcaFeedback (HblKey)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_gca_feedback_date ON GcaFeedback (FeedbackDate)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_gca_feedback_lane ON GcaFeedback (Lane)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_gca_feedback_cat ON GcaFeedback (Category)")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS GcaImportMeta (
            ID INTEGER PRIMARY KEY CHECK (ID = 1),
            Filename TEXT NOT NULL DEFAULT '',
            ImportedAt TEXT NOT NULL DEFAULT '',
            BookingCount INTEGER NOT NULL DEFAULT 0,
            FeedbackCount INTEGER NOT NULL DEFAULT 0
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS SchemaVersion (
            ID INTEGER PRIMARY KEY CHECK (ID = 1),
            Version INTEGER NOT NULL
        )
    """)
    conn.execute(_sql("""
        CREATE TABLE IF NOT EXISTS TwPrefillShipments (
            ID INTEGER PRIMARY KEY AUTOINCREMENT,
            ShipmentId TEXT NOT NULL DEFAULT '',
            Shipper TEXT NOT NULL DEFAULT '',
            ShipperName TEXT NOT NULL DEFAULT '',
            ShipperLetters TEXT NOT NULL DEFAULT '',
            Consignee TEXT NOT NULL DEFAULT '',
            ConsigneeName TEXT NOT NULL DEFAULT '',
            ConsigneeLetters TEXT NOT NULL DEFAULT '',
            Origin TEXT NOT NULL DEFAULT '',
            Dest TEXT NOT NULL DEFAULT '',
            Incoterm TEXT NOT NULL DEFAULT '',
            SvcLevel TEXT NOT NULL DEFAULT '',
            HblMode TEXT NOT NULL DEFAULT '',
            PickupCfs TEXT NOT NULL DEFAULT '',
            PickupAgent TEXT NOT NULL DEFAULT '',
            DeliveryAgent TEXT NOT NULL DEFAULT '',
            ControllingAgent TEXT NOT NULL DEFAULT '',
            ControllingCustomer TEXT NOT NULL DEFAULT '',
            Stackability TEXT NOT NULL DEFAULT '',
            BusinessUnit TEXT NOT NULL DEFAULT '',
            PlannedDischarge TEXT NOT NULL DEFAULT '',
            ShipperAddress TEXT NOT NULL DEFAULT '',
            ConsigneeAddress TEXT NOT NULL DEFAULT ''
        )
    """))
    conn.execute("""
        CREATE TABLE IF NOT EXISTS TwPrefillMeta (
            ID INTEGER PRIMARY KEY CHECK (ID = 1),
            Filename TEXT NOT NULL DEFAULT '',
            ImportedAt TEXT NOT NULL DEFAULT '',
            RowCount INTEGER NOT NULL DEFAULT 0
        )
    """)
    blob_type = "BYTEA" if using_postgres() else "BLOB"
    conn.execute(f"""
        CREATE TABLE IF NOT EXISTS FileBlobs (
            StoredName TEXT PRIMARY KEY,
            Data {blob_type} NOT NULL
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS AccessSessions (
            TokenHash TEXT PRIMARY KEY,
            CreatedAt TEXT NOT NULL,
            ExpiresAt TEXT NOT NULL,
            PasswordStamp TEXT NOT NULL DEFAULT ''
        )
    """)
    session_columns = table_columns(conn, "AccessSessions")
    if "PasswordStamp" not in session_columns and "passwordstamp" not in session_columns:
        conn.execute(
            "ALTER TABLE AccessSessions ADD COLUMN PasswordStamp TEXT NOT NULL DEFAULT ''"
        )
    _ensure_rag_fts(conn)


def _ensure_rag_fts(conn):
    if using_postgres():
        if not has_column(conn, "RagChunks", "SearchTsv"):
            conn.execute(
                """
                ALTER TABLE RagChunks ADD COLUMN SearchTsv tsvector
                GENERATED ALWAYS AS (
                    to_tsvector(
                        'simple',
                        coalesce(Title, '') || ' ' || coalesce(Locator, '') || ' ' || coalesce(Body, '')
                    )
                ) STORED
                """
            )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_rag_chunks_tsv ON RagChunks USING GIN (SearchTsv)")
        return
    try:
        conn.execute("""
            CREATE VIRTUAL TABLE IF NOT EXISTS RagChunksFts USING fts5(
                Title,
                Locator,
                Body,
                content='RagChunks',
                content_rowid='ID',
                tokenize='porter unicode61'
            )
        """)
        conn.execute("""
            CREATE TRIGGER IF NOT EXISTS rag_chunks_ai AFTER INSERT ON RagChunks BEGIN
                INSERT INTO RagChunksFts(rowid, Title, Locator, Body)
                VALUES (new.ID, new.Title, new.Locator, new.Body);
            END
        """)
        conn.execute("""
            CREATE TRIGGER IF NOT EXISTS rag_chunks_ad AFTER DELETE ON RagChunks BEGIN
                INSERT INTO RagChunksFts(RagChunksFts, rowid, Title, Locator, Body)
                VALUES ('delete', old.ID, old.Title, old.Locator, old.Body);
            END
        """)
        conn.execute("""
            CREATE TRIGGER IF NOT EXISTS rag_chunks_au AFTER UPDATE ON RagChunks BEGIN
                INSERT INTO RagChunksFts(RagChunksFts, rowid, Title, Locator, Body)
                VALUES ('delete', old.ID, old.Title, old.Locator, old.Body);
                INSERT INTO RagChunksFts(rowid, Title, Locator, Body)
                VALUES (new.ID, new.Title, new.Locator, new.Body);
            END
        """)
    except OperationalError:
        pass


LCL_TABLES = {"LclShipments", "LclShipments_staging"}
LCL_SHIPMENTS_DDL = """
    ID INTEGER PRIMARY KEY AUTOINCREMENT,
    ShipmentID TEXT NOT NULL DEFAULT '',
    Direction TEXT NOT NULL DEFAULT '',
    Year TEXT NOT NULL DEFAULT '',
    MonthName TEXT NOT NULL DEFAULT '',
    YearMonth TEXT NOT NULL DEFAULT '',
    JobBranch TEXT NOT NULL DEFAULT '',
    DestCtry TEXT NOT NULL DEFAULT '',
    CountryName TEXT NOT NULL DEFAULT '',
    Customer TEXT NOT NULL DEFAULT '',
    IsBosch INTEGER NOT NULL DEFAULT 0,
    Weight REAL,
    Volume REAL,
    DimensionRaw TEXT NOT NULL DEFAULT '',
    Pieces REAL,
    DimL REAL,
    DimW REAL,
    DimH REAL,
    Chargeable REAL
"""


def create_lcl_shipments_table(conn, name="LclShipments"):
    if name not in LCL_TABLES:
        raise ValueError("invalid LCL table name")
    conn.execute(f"CREATE TABLE IF NOT EXISTS {name} ({LCL_SHIPMENTS_DDL})")


def create_lcl_indexes(conn, table="LclShipments"):
    if table not in LCL_TABLES:
        raise ValueError("invalid LCL table name")
    conn.execute(f"CREATE INDEX IF NOT EXISTS idx_lcl_year ON {table} (Year)")
    conn.execute(f"CREATE INDEX IF NOT EXISTS idx_lcl_month ON {table} (MonthName)")
    conn.execute(f"CREATE INDEX IF NOT EXISTS idx_lcl_year_month ON {table} (Year, MonthName)")
    conn.execute(f"CREATE INDEX IF NOT EXISTS idx_lcl_branch ON {table} (JobBranch)")
    conn.execute(f"CREATE INDEX IF NOT EXISTS idx_lcl_direction ON {table} (Direction)")
    conn.execute(f"CREATE INDEX IF NOT EXISTS idx_lcl_dest ON {table} (DestCtry)")
    conn.execute(f"CREATE INDEX IF NOT EXISTS idx_lcl_dest_name ON {table} (DestCtry, CountryName)")
    conn.execute(f"CREATE INDEX IF NOT EXISTS idx_lcl_bosch ON {table} (IsBosch)")
    conn.execute(f"CREATE INDEX IF NOT EXISTS idx_lcl_customer ON {table} (Customer)")


def _lcl_shipment_index_ready(conn):
    if using_postgres():
        row = conn.execute(
            """
            SELECT 1 FROM pg_indexes
            WHERE tablename = 'lclshipments' AND indexname = 'idx_lcl_shipment_id'
            """
        ).fetchone()
        return row is not None
    row = conn.execute(
        """
        SELECT 1 FROM sqlite_master
        WHERE type = 'index' AND name = 'idx_lcl_shipment_id'
        """
    ).fetchone()
    return row is not None


def ensure_lcl_shipment_id_unique(conn):
    if not table_exists(conn, "LclShipments"):
        return
    if _lcl_shipment_index_ready(conn):
        return
    conn.execute(
        """
        DELETE FROM LclShipments
        WHERE ShipmentID <> ''
          AND ID NOT IN (
            SELECT ID FROM (
              SELECT MAX(ID) AS ID FROM LclShipments
              WHERE ShipmentID <> ''
              GROUP BY ShipmentID
            )
          )
        """
    )
    conn.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS idx_lcl_shipment_id
        ON LclShipments (ShipmentID)
        WHERE ShipmentID <> ''
        """
    )
    conn.execute("DROP TABLE IF EXISTS LclShipments_staging")
    conn.commit()


def _ensure_unlocodes_fts(conn):
    if using_postgres():
        if not has_column(conn, "Unlocodes", "SearchTsv"):
            conn.execute(
                """
                ALTER TABLE Unlocodes ADD COLUMN SearchTsv tsvector
                GENERATED ALWAYS AS (
                    to_tsvector(
                        'simple',
                        coalesce(PortName, '') || ' ' || coalesce(UnCode, '') || ' ' ||
                        coalesce(CountryCode, '') || ' ' || coalesce(CountryName, '') || ' ' ||
                        coalesce(SearchText, '')
                    )
                ) STORED
                """
            )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_unlocodes_tsv ON Unlocodes USING GIN (SearchTsv)")
        return
    try:
        conn.execute("""
            CREATE VIRTUAL TABLE IF NOT EXISTS UnlocodesFts USING fts5(
                PortName,
                UnCode,
                CountryCode,
                CountryName,
                content='Unlocodes',
                content_rowid='ID',
                tokenize='unicode61'
            )
        """)
        conn.execute("""
            CREATE TRIGGER IF NOT EXISTS unlocodes_ai AFTER INSERT ON Unlocodes BEGIN
                INSERT INTO UnlocodesFts(rowid, PortName, UnCode, CountryCode, CountryName)
                VALUES (new.ID, new.PortName, new.UnCode, new.CountryCode, new.CountryName);
            END
        """)
        conn.execute("""
            CREATE TRIGGER IF NOT EXISTS unlocodes_ad AFTER DELETE ON Unlocodes BEGIN
                INSERT INTO UnlocodesFts(UnlocodesFts, rowid, PortName, UnCode, CountryCode, CountryName)
                VALUES ('delete', old.ID, old.PortName, old.UnCode, old.CountryCode, old.CountryName);
            END
        """)
        conn.execute("""
            CREATE TRIGGER IF NOT EXISTS unlocodes_au AFTER UPDATE ON Unlocodes BEGIN
                INSERT INTO UnlocodesFts(UnlocodesFts, rowid, PortName, UnCode, CountryCode, CountryName)
                VALUES ('delete', old.ID, old.PortName, old.UnCode, old.CountryCode, old.CountryName);
                INSERT INTO UnlocodesFts(rowid, PortName, UnCode, CountryCode, CountryName)
                VALUES (new.ID, new.PortName, new.UnCode, new.CountryCode, new.CountryName);
            END
        """)
    except OperationalError:
        pass


def rebuild_unlocodes_fts(conn):
    if using_postgres():
        return None
    try:
        conn.execute("INSERT INTO UnlocodesFts(UnlocodesFts) VALUES('rebuild')")
    except OperationalError:
        pass


ICB_FTS_COLS = (
    "Country",
    "Location",
    "Branch",
    "Unloco",
    "GroupCode",
    "GroupName",
    "AgentCode",
    "IcbCode",
    "Notes",
)


def _ensure_icb_fts(conn):
    if using_postgres():
        if not has_column(conn, "IcbStations", "SearchTsv"):
            expr = " || ' ' || ".join(f"coalesce({name}, '')" for name in ICB_FTS_COLS)
            conn.execute(
                f"""
                ALTER TABLE IcbStations ADD COLUMN SearchTsv tsvector
                GENERATED ALWAYS AS (to_tsvector('simple', {expr})) STORED
                """
            )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_icb_stations_tsv ON IcbStations USING GIN (SearchTsv)")
        return
    cols = ", ".join(ICB_FTS_COLS)
    new_vals = ", ".join(f"new.{name}" for name in ICB_FTS_COLS)
    old_vals = ", ".join(f"old.{name}" for name in ICB_FTS_COLS)
    try:
        conn.execute(
            f"""
            CREATE VIRTUAL TABLE IF NOT EXISTS IcbStationsFts USING fts5(
                {cols},
                content='IcbStations',
                content_rowid='ID',
                tokenize='unicode61'
            )
            """
        )
        conn.execute(
            f"""
            CREATE TRIGGER IF NOT EXISTS icb_stations_ai AFTER INSERT ON IcbStations BEGIN
                INSERT INTO IcbStationsFts(rowid, {cols})
                VALUES (new.ID, {new_vals});
            END
            """
        )
        conn.execute(
            f"""
            CREATE TRIGGER IF NOT EXISTS icb_stations_ad AFTER DELETE ON IcbStations BEGIN
                INSERT INTO IcbStationsFts(IcbStationsFts, rowid, {cols})
                VALUES ('delete', old.ID, {old_vals});
            END
            """
        )
        conn.execute(
            f"""
            CREATE TRIGGER IF NOT EXISTS icb_stations_au AFTER UPDATE ON IcbStations BEGIN
                INSERT INTO IcbStationsFts(IcbStationsFts, rowid, {cols})
                VALUES ('delete', old.ID, {old_vals});
                INSERT INTO IcbStationsFts(rowid, {cols})
                VALUES (new.ID, {new_vals});
            END
            """
        )
    except OperationalError:
        pass


def rebuild_icb_fts(conn):
    if using_postgres():
        return None
    try:
        conn.execute("INSERT INTO IcbStationsFts(IcbStationsFts) VALUES('rebuild')")
    except OperationalError:
        pass


def _ensure_case_identifier_columns(conn):
    columns = table_columns(conn, "Cases")
    if "BookingOrderId" not in columns and "bookingorderid" not in columns:
        conn.execute("ALTER TABLE Cases ADD COLUMN BookingOrderId TEXT NOT NULL DEFAULT ''")
    if "ShipmentNumber" not in columns and "shipmentnumber" not in columns:
        conn.execute("ALTER TABLE Cases ADD COLUMN ShipmentNumber TEXT NOT NULL DEFAULT ''")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_cases_booking ON Cases (BookingOrderId)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_cases_shipment ON Cases (ShipmentNumber)")


def _ensure_leave_plan_columns(conn):
    columns = table_columns(conn, "LeavePlans")
    if "Remark" not in columns and "remark" not in columns:
        conn.execute("ALTER TABLE LeavePlans ADD COLUMN Remark TEXT NOT NULL DEFAULT ''")


def _ensure_activity_log_columns(conn):
    columns = table_columns(conn, "ActivityLogs")
    additions = (
        ("EventId", "TEXT NOT NULL DEFAULT ''"),
        ("RequestId", "TEXT NOT NULL DEFAULT ''"),
        ("Module", "TEXT NOT NULL DEFAULT ''"),
        ("ActionCode", "TEXT NOT NULL DEFAULT ''"),
        ("Outcome", "TEXT NOT NULL DEFAULT ''"),
        ("Severity", "TEXT NOT NULL DEFAULT ''"),
        ("ResourceType", "TEXT NOT NULL DEFAULT ''"),
        ("ResourceId", "TEXT NOT NULL DEFAULT ''"),
        ("Summary", "TEXT NOT NULL DEFAULT ''"),
        ("UserAgent", "TEXT NOT NULL DEFAULT ''"),
    )
    for name, definition in additions:
        if name not in columns and name.lower() not in columns:
            conn.execute(f"ALTER TABLE ActivityLogs ADD COLUMN {name} {definition}")


def _backfill_activity_logs(conn):
    conn.execute(
        """
        UPDATE ActivityLogs
        SET Outcome='failure', Severity='warning'
        WHERE Outcome='' AND lower(Action) LIKE '%fail%'
        """
    )
    conn.execute(
        """
        UPDATE ActivityLogs
        SET Outcome='success', Severity='info'
        WHERE Outcome=''
        """
    )
    conn.execute(
        """
        UPDATE ActivityLogs
        SET Summary=Detail
        WHERE Summary='' AND Detail!=''
        """
    )


def _schema_version(conn):
    row = conn.execute("SELECT Version FROM SchemaVersion WHERE ID=1").fetchone()
    return row["Version"] if row else 0


def _set_schema_version(conn, version):
    conn.execute(
        """
        INSERT INTO SchemaVersion (ID, Version) VALUES (1, ?)
        ON CONFLICT(ID) DO UPDATE SET Version=excluded.Version
        """,
        (version,),
    )


def _run_once_side_effects(conn):
    for row in conn.execute("SELECT ID, Customer FROM CustomerRemarks"):
        conn.execute(
            "UPDATE CustomerRemarks SET CustomerLetters=? WHERE ID=?",
            (letters_only(row["Customer"]), row["ID"]),
        )
    conn.execute(
        """
        DELETE FROM ActivityLogs
        WHERE lower(Action) IN (
            'opened malstar_toolkit',
            'opened add form',
            'opened edit form',
            'opened section',
            'copied cell',
            'copy failed',
            'delete cancelled',
            'csv import started',
            'search',
            'list records',
            'ui event',
            'malstar_toolkit started',
            'file preview failed'
        )
        OR Action LIKE 'Opened %'
        OR Action LIKE 'Copied %'
        OR Action LIKE 'GET %'
        OR Action LIKE 'POST %'
        OR Action LIKE 'PUT %'
        OR Action LIKE 'PATCH %'
        OR Action LIKE 'DELETE %'
        """
    )
    count = conn.execute("SELECT COUNT(*) FROM CustomerRemarks").fetchone()[0]
    if count == 0:
        seeds = [
            ("CQN", "Demo Customer A", "Priority customer", "Weekly review", "Active"),
            ("SHA", "Demo Customer B", "Standard process", "", "Active"),
            ("HKG", "Demo Customer C", "Check instruction", "Confirm before release", ""),
        ]
        conn.executemany(
            """
            INSERT INTO CustomerRemarks
                (CTRLOrgcode, Customer, CustomerLetters, Remark1, Remark2, Remark3)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            [
                (org, customer, letters_only(customer), remark1, remark2, remark3)
                for org, customer, remark1, remark2, remark3 in seeds
            ],
        )


def migrate():
    try:
        UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    with get_connection() as conn:
        _create_tables(conn)
        current = _schema_version(conn)
        if current < 1:
            _run_once_side_effects(conn)
            _set_schema_version(conn, 1)
        if current < 2:
            _ensure_activity_log_columns(conn)
            _backfill_activity_logs(conn)
            _set_schema_version(conn, 2)
        if current < 3:
            _set_schema_version(conn, 3)
        if current < 4:
            _set_schema_version(conn, 4)
        if current < 6:
            try:
                conn.execute(
                    """
                    UPDATE Unlocodes
                    SET SearchText = trim(PortName || ' ' || UnCode || ' ' || CountryCode || ' ' || CountryName)
                    """
                )
            except DatabaseError:
                pass
            _ensure_unlocodes_fts(conn)
            rebuild_unlocodes_fts(conn)
            _set_schema_version(conn, 6)
        if current < 7:
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_customer_remarks_updated "
                "ON CustomerRemarks (UpdateTime DESC, ID DESC)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_unloco_list "
                "ON Unlocodes (CountryCode, PortName, UnCode, ID)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_icb_list "
                "ON IcbStations (Country, Location, Branch, ID)"
            )
            _ensure_icb_fts(conn)
            rebuild_icb_fts(conn)
            _set_schema_version(conn, 7)
        if current < 8:
            _set_schema_version(conn, 8)
        if current < 9:
            ensure_lcl_shipment_id_unique(conn)
            _set_schema_version(conn, 9)
        if current < 10:
            _set_schema_version(conn, 10)
        if current < 11:
            _ensure_leave_plan_columns(conn)
            _set_schema_version(conn, 11)
        if current < 13:
            _ensure_case_identifier_columns(conn)
            _set_schema_version(conn, 13)
        if current < SCHEMA_VERSION:
            _set_schema_version(conn, SCHEMA_VERSION)
