use crate::api::{Api, Payload};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::{
    env, fs,
    net::TcpListener,
    os::unix::fs::{PermissionsExt, symlink},
    path::{Path, PathBuf},
    process::{Child, Command, Stdio},
    thread,
    time::{Duration, Instant},
};
use tempfile::TempDir;

pub const CHANGE: &str = "docs/openspec/changes/message";
const SPEC: &str = "## ADDED Requirements

### Requirement: Change message
The message SHALL change.

### Requirement: Other display
The other display SHALL stay readable.
";

pub struct Fixture {
    pub api: Api,
    pub repo: PathBuf,
    pub base: String,
    server: Process,
    home: TempDir,
}

struct Process(Child);

impl Drop for Process {
    fn drop(&mut self) {
        let _ = self.0.kill();
        let _ = self.0.wait();
    }
}

fn output(cmd: &mut Command) -> String {
    let result = cmd.output().unwrap();
    assert!(
        result.status.success(),
        "{cmd:?}: {}",
        String::from_utf8_lossy(&result.stderr)
    );
    String::from_utf8(result.stdout).unwrap().trim().to_owned()
}

fn init_repo(repo: &Path) {
    let change = repo.join(CHANGE);
    fs::create_dir_all(change.join("specs/display")).unwrap();
    fs::create_dir(repo.join("src")).unwrap();
    fs::create_dir(repo.join(".kata")).unwrap();
    fs::write(repo.join("src/message"), "before\n").unwrap();
    fs::write(change.join("specs/display/spec.md"), SPEC).unwrap();
    fs::write(
        change.join("tasks.md"),
        "- [ ] Change [requirement:1]\n- [ ] Other [requirement:2]\n",
    )
    .unwrap();
    let check = "test -s src/message\n";
    fs::write(repo.join("check"), check).unwrap();
    let hash: String = Sha256::digest(check).iter().map(|b| format!("{b:02x}")).collect();
    let contract = json!({
        "version": 1, "stack": {"name":"test","root":"."},
        "definition_of_done": {"require":["Verify the message"]},
        "architecture": {"domain":["src"]},
        "slicing": {"requirements_per_run":1,"max_changed_files":2},
        "checks": {"candidate_only":[{
            "name":"candidate", "argv":["sh","check"],
            "integrity":[{"path":"check","sha256":hash}]
        }]}
    });
    fs::write(repo.join(".kata/project.json"), contract.to_string()).unwrap();
}

fn discovery(root: &Path) {
    // Kata clears PATH before invoking an adapter. Pin Node from the provisioned toolchain.
    let node = output(Command::new("node").args(["-p", "process.execPath"]));
    let source = format!("#!{node}\n{}", include_str!("adapter.mts"));
    let mut roles = json!({});
    for role in [
        "plan",
        "implement",
        "acceptance",
        "maintainability",
        "supervisor",
        "repair",
        "docker",
    ] {
        let path = root.join(format!("{role}.mts"));
        fs::write(&path, &source).unwrap();
        fs::set_permissions(&path, fs::Permissions::from_mode(0o700)).unwrap();
        if role == "docker" {
            symlink(path, root.join("docker")).unwrap();
        } else {
            roles[role] = json!(path);
        }
    }
    let flow: Value = serde_json::from_str(include_str!("flow.json")).unwrap();
    let config = json!({"runners":[{"id":"pi","name":"Pi","available":true}],
                        "adapters":{"pi":roles},"flows":[flow]});
    fs::write(root.join("discovery.json"), config.to_string()).unwrap();
}

fn command(root: &Path, name: &str) -> Command {
    let mut cmd = Command::new(name);
    cmd.env_clear().current_dir(root).env("HOME", root).env(
        "PATH",
        env::join_paths(std::iter::once(root.to_owned()).chain(env::split_paths(&env::var_os("PATH").unwrap())))
            .unwrap(),
    );
    cmd
}

fn kata(root: &Path) -> Command {
    let mut cmd = command(root, env!("CARGO_BIN_EXE_kata"));
    cmd.env("APP_ENV", "testing")
        .env("APP_KEY", "base64:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=")
        .env("DB_CONNECTION", "sqlite")
        .env("DATABASE_URL", format!("sqlite:{}/test.sqlite", root.display()))
        .env("SESSION_DRIVER", "memory")
        .env("CACHE_STORE", "memory")
        .env("QUEUE_CONNECTION", "database")
        .env("WORKFLOW_STORE", "database")
        .env("BROADCAST_CONNECTION", "discard")
        .env("MAIL_MAILER", "log")
        .env("INERTIA_SSR", "false")
        .env("OTEL_SDK_DISABLED", "true")
        .env("TOKIO_WORKER_THREADS", "2")
        .env("SECRET", "must-not-reach-adapters")
        .env("SDLC_FEATURE_WORKSPACE_ROOTS", root)
        .env("SDLC_FEATURE_PROJECTS", root.join("projects.json"))
        .env("KATA_DISCOVERY_CONFIG", root.join("discovery.json"))
        .env("KATA_SCRATCH_ROOT", root.join("scratch"));
    cmd
}

fn register_project(root: &Path, repo: &Path) -> String {
    for args in [
        &["init", "-q", "-b", "main"][..],
        &["config", "user.name", "Test"],
        &["config", "user.email", "test@example.invalid"],
        &["add", "."],
        &["commit", "-qm", "base"],
    ] {
        output(command(root, "git").current_dir(repo).args(args));
    }
    let base = output(command(root, "git").current_dir(repo).args(["rev-parse", "HEAD"]));
    let project = json!({"messages":{
        "name":"Messages","checkout":repo,"base_branch":"main","github_repo":"test/messages",
        "allowed_paths":["src"],"check_image":"fixture",
        "checks":[{"name":"base","argv":["test","-s","src/message"]}]
    }});
    fs::write(root.join("projects.json"), project.to_string()).unwrap();
    base
}

fn serve(root: &Path) -> (Api, Process) {
    let port = TcpListener::bind("127.0.0.1:0").unwrap().local_addr().unwrap().port();
    let origin = format!("http://127.0.0.1:{port}");
    let api = Api::new(&origin);
    let server = Process(
        kata(root)
            .env("SERVER_HOST", "127.0.0.1")
            .env("SERVER_PORT", port.to_string())
            .env("APP_URL", origin)
            .stdout(Stdio::null())
            .spawn()
            .unwrap(),
    );
    (api, server)
}

impl Fixture {
    pub fn new() -> Self {
        let home = tempfile::tempdir().unwrap();
        let root = home.path().canonicalize().unwrap();
        let repo = root.join("repo");
        init_repo(&repo);
        discovery(&root);
        fs::create_dir(root.join("scratch")).unwrap();
        fs::write(root.join("test.sqlite"), "").unwrap();
        let base = register_project(&root, &repo);
        output(kata(&root).args(["migrate", "--force"]));
        let (api, server) = serve(&root);
        let mut fixture = Self {
            api,
            repo,
            base,
            server,
            home,
        };
        fixture.wait_until_ready();
        fixture
    }

    fn wait_until_ready(&mut self) {
        let deadline = Instant::now() + Duration::from_secs(20);
        while !self.api.ready() {
            assert_eq!(self.server.0.try_wait().unwrap(), None, "Kata exited before startup");
            assert!(Instant::now() < deadline, "Kata server not ready");
            thread::sleep(Duration::from_millis(50));
        }
    }

    pub fn payload(&self) -> Payload {
        self.api.payload(&self.base)
    }

    pub fn start(&self) -> String {
        self.api.launch(&self.payload()).id
    }

    pub fn imported(&self, title: &str) -> String {
        let mut payload = self.payload();
        payload.openspec = self.api.imported(title);
        self.api.launch(&payload).id
    }

    pub fn git(&self, args: &[&str]) -> String {
        output(command(self.home.path(), "git").current_dir(&self.repo).args(args))
    }

    pub fn jj(&self, args: &[&str]) -> String {
        output(command(self.home.path(), "jj").current_dir(&self.repo).args(args))
    }

    pub fn configure_jj(&self) {
        fs::write(
            self.home.path().join(".jjconfig.toml"),
            "[user]\nname = \"Test\"\nemail = \"test@example.invalid\"\n",
        )
        .unwrap();
        self.jj(&["git", "init", "--colocate"]);
        self.change_project("base_branch", "jj:@-");
    }

    pub fn change_project(&self, key: &str, value: &str) {
        let path = self.home.path().join("projects.json");
        let mut projects: Value = serde_json::from_slice(&fs::read(&path).unwrap()).unwrap();
        projects["messages"][key] = json!(value);
        fs::write(path, projects.to_string()).unwrap();
    }

    fn worker(&self, options: &[&str]) -> Process {
        let root = self.home.path().canonicalize().unwrap();
        Process(
            kata(&root)
                .args(["queue:work", "--stop-when-empty"])
                .args(options)
                .stdout(Stdio::null())
                .spawn()
                .unwrap(),
        )
    }

    pub fn drain(&self, options: &[&str]) {
        self.worker(options).finish();
    }

    pub fn intervene(&self, owner: &str, change: impl FnOnce()) -> String {
        let mut worker = self.worker(&[]);
        let deadline = Instant::now() + Duration::from_secs(45);
        while !self.home.path().join("started").exists() {
            assert_eq!(
                worker.0.try_wait().unwrap(),
                None,
                "worker exited before implementation"
            );
            assert!(Instant::now() < deadline, "implementation never started");
            thread::sleep(Duration::from_millis(50));
        }
        let child = self.api.supervisor(owner).active_child.unwrap();
        change();
        fs::write(self.home.path().join("release"), "").unwrap();
        worker.finish();
        child
    }
}

impl Process {
    fn finish(mut self) {
        let deadline = Instant::now() + Duration::from_secs(120);
        loop {
            if let Some(status) = self.0.try_wait().unwrap() {
                assert!(status.success(), "worker failed: {status}");
                return;
            }
            assert!(Instant::now() < deadline, "worker timed out");
            thread::sleep(Duration::from_millis(50));
        }
    }
}
