mod user;

pub use user::{User, UserFactory};

#[laravel::model::model(table = "kata_runs")]
pub struct KataRun {
    pub id: String,
    #[column("created_at")]
    pub created: String,
    #[column("updated_at")]
    pub updated: String,
    pub payload: String,
}
